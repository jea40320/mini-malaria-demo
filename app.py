from flask import Flask, render_template, request, redirect, url_for, jsonify, send_file
from datetime import date
import sqlite3
from db import get_db_connection, DB_PATH
from werkzeug.exceptions import HTTPException
from pathlib import Path
import re
import uuid
import math
from werkzeug.utils import secure_filename
import json
import csv
import io


from ingestion.village_review import (
    households_outside_malawi,
    households_without_head,
    items_to_review,
    resolve_item,
    save_head_name,
    save_location,
)
from ingestion.import_households import (
    prepare_database,
    preview_household_csv,
    import_households,
    prepare_household_review,
    execute_household_review,
    SAMPLE_PREFIX,
    STANDARD_FIELDS,
)


app = Flask(
    __name__,
    template_folder="app/templates",
    static_folder="app/static"
)


# the model db that "Reset demo data" goes back to (and shifts dates forwards relative to when the demo data was created so that there isn't a big gap up to today).
DEMO_START_DB = DB_PATH.with_name("charity_data_demo_start.db")


def calculate_percentile(values, percentile):
    """Calculate a percentile using linear interpolation."""

    if not values:
        return None

    values = sorted(values)

    position = (len(values) - 1) * percentile
    lower = math.floor(position)
    upper = math.ceil(position)

    if lower == upper:
        return values[lower]

    fraction = position - lower

    return (
        values[lower] * (1 - fraction)
        + values[upper] * fraction
    )


@app.route("/")
def home():
    return render_template("index.html")


# Household reg

@app.route("/register", methods=["GET", "POST"])
def register():

    conn = get_db_connection()

    try:
        districts = conn.execute("""
            SELECT district_id, district_name
            FROM district
            ORDER BY district_name
        """).fetchall()

        if request.method == "POST":

            errors = []

            # Read and validate whole-number fields
            def get_integer(field, label):
                value = request.form.get(field, "").strip()

                try:
                    return int(value)
                except ValueError:
                    errors.append(f"{label} must be a whole number.")
                    return None

            # Read and validate optional decimal fields
            def get_optional_float(field, label):
                value = request.form.get(field, "").strip()

                if not value:
                    return None

                try:
                    number = float(value)

                    if not math.isfinite(number):
                        raise ValueError

                    return number

                except ValueError:
                    errors.append(f"{label} must be a valid number.")
                    return None

            district_id = get_integer("district_id", "District")
            village_id = get_integer("village_id", "Village")

            household_members = get_integer(
                "household_members", "Household members"
            )

            sleeping_spaces = get_integer(
                "sleeping_spaces", "Sleeping spaces"
            )

            existing_nets = get_integer(
                "existing_nets", "Existing nets"
            )

            visit_date = request.form.get("visit_date", "").strip()

            household_head_name = request.form.get(
                "household_head_name", ""
            ).strip() or None

            latitude = get_optional_float("latitude", "Latitude")
            longitude = get_optional_float("longitude", "Longitude")

            location_accuracy = get_optional_float(
                "location_accuracy", "GPS accuracy"
            )

            # Check numeric values
            if household_members is not None and household_members <= 0:
                errors.append("Household members must be greater than zero.")

            if sleeping_spaces is not None and sleeping_spaces <= 0:
                errors.append("Sleeping spaces must be greater than zero.")

            if existing_nets is not None and existing_nets < 0:
                errors.append("Existing nets cannot be negative.")

            # Validate GPS coordinates
            has_latitude = latitude is not None
            has_longitude = longitude is not None

            if has_latitude != has_longitude:
                errors.append(
                    "Both latitude and longitude must be supplied together."
                )

            if latitude is not None and not -90 <= latitude <= 90:
                errors.append("Latitude must be between -90 and 90.")

            if longitude is not None and not -180 <= longitude <= 180:
                errors.append("Longitude must be between -180 and 180.")

            if location_accuracy is not None and location_accuracy < 0:
                errors.append("GPS accuracy cannot be negative.")

            if location_accuracy is not None and not (
                has_latitude and has_longitude
            ):
                errors.append(
                    "GPS accuracy can only be supplied with GPS coordinates."
                )

            # Require either GPS coordinates or a household head's name
            has_gps = has_latitude and has_longitude

            if not has_gps and not household_head_name:
                errors.append(
                    "Please capture the household GPS location "
                    "or enter the head of household's name."
                )

            # Check visit date
            try:
                date.fromisoformat(visit_date)
            except ValueError:
                errors.append("Please enter a valid visit date.")

            # Check that the village belongs to the selected district
            if not errors:

                village = conn.execute("""
                    SELECT village_id
                    FROM village
                    WHERE village_id = ?
                      AND district_id = ?
                """, (village_id, district_id)).fetchone()

                if village is None:
                    errors.append(
                        "Please select a valid village and district."
                    )

            # Return the form if validation fails
            if errors:
                return render_template(
                    "household_registration.html",
                    districts=districts,
                    today=date.today().isoformat(),
                    form_data=request.form,
                    errors=errors
                )

            # Insert the household
            cursor = conn.execute("""
                INSERT INTO household (
                    village_id,
                    household_members,
                    sleeping_spaces,
                    existing_nets,
                    fieldworker_code,
                    visit_date,
                    household_head_name,
                    latitude,
                    longitude,
                    location_accuracy
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                village_id,
                household_members,
                sleeping_spaces,
                existing_nets,
                "FW-001",
                visit_date,
                household_head_name,
                latitude,
                longitude,
                location_accuracy
            ))

            # Generate the household reference
            household_id = cursor.lastrowid
            household_ref = f"HH-{household_id:06d}"

            conn.execute("""
                UPDATE household
                SET household_ref = ?
                WHERE household_id = ?
            """, (household_ref, household_id))

            conn.commit()

            return redirect(
                url_for(
                    "registration_confirmation",
                    household_id=household_id
                )
            )

        return render_template(
            "household_registration.html",
            districts=districts,
            today=date.today().isoformat(),
            form_data={}
        )

    finally:
        conn.close()


# Registration confirmation

@app.route("/registration/<int:household_id>")
def registration_confirmation(household_id):

    conn = get_db_connection()

    try:
        household = conn.execute("""
            SELECT
                h.household_ref,
                h.household_members,
                h.sleeping_spaces,
                h.existing_nets,
                h.fieldworker_code,
                h.visit_date,
                h.household_head_name,
                h.latitude,
                h.longitude,
                h.location_accuracy,
                v.village_name,
                d.district_name,
                c.country_name
            FROM household h
            JOIN village v ON h.village_id = v.village_id
            JOIN district d ON v.district_id = d.district_id
            JOIN country c ON d.country_code = c.country_code
            WHERE h.household_id = ?
        """, (household_id,)).fetchone()

        if household is None:
            return "Registration not found", 404

        return render_template(
            "confirmation.html",
            household=household
        )

    finally:
        conn.close()


# Village lookup

@app.route("/villages/<int:district_id>")
def get_villages(district_id):

    conn = get_db_connection()

    villages = conn.execute("""
        SELECT village_id, village_name
        FROM village
        WHERE district_id = ?
        ORDER BY village_name
    """, (district_id,)).fetchall()

    conn.close()

    return jsonify([
        {
            "village_id": village["village_id"],
            "village_name": village["village_name"]
        }
        for village in villages
    ])


# Household CSV import

UPLOAD_FOLDER = Path(__file__).resolve().parent / "data" / "uploads"
UPLOAD_FOLDER.mkdir(parents=True, exist_ok=True)


def valid_upload_id(upload_id):
    return (
        len(upload_id) == 32
        and all(
            character in "0123456789abcdef"
            for character in upload_id
        )
    )


@app.errorhandler(Exception)
def friendly_import_error(error):

    # Show import problems on the upload page instead of a crash screen.
    if isinstance(error, HTTPException) or not request.path.startswith("/import"):
        if isinstance(error, HTTPException):
            return error
        raise error

    app.logger.exception("Import failed")

    message = (
        str(error) if isinstance(error, ValueError)
        else "Something went wrong with that file. Please check it and try again."
    )

    return render_template("import_upload.html", errors=[message]), 400


# "try a sample" files: number, file name, reference prefix and the start of the made-up head names.
SAMPLES = [
    (1, "03_partner_messy_demo.csv", "P03-HH-", "Demo-Head 60"),
    (2, "partner_01_household_registration.csv", "P01-HH-", "Demo-Head 50"),
    (3, "02_partner_household_data.csv", "P02-HH-", "Demo-Head 70"),
]


def unused_samples():
    """Samples not yet imported. Reset makes them all available again."""
    conn = get_db_connection()

    try:
        rows = conn.execute(
            "SELECT filename FROM import_batch WHERE filename LIKE ?",
            (f"{SAMPLE_PREFIX}%",)
        ).fetchall()
    finally:
        conn.close()

    used = set()

    for row in rows:
        match = re.match(rf"{SAMPLE_PREFIX}(\d)_", row[0])
        # Imports made before the samples were numbered used the first one
        used.add(int(match.group(1)) if match else 1)

    return [sample for sample in SAMPLES if sample[0] not in used]


@app.route("/import/sample", methods=["POST"])
def import_sample():

    remaining = unused_samples()

    if not remaining:
        return redirect(url_for("import_data"))

    number, file_name, ref_prefix, name_prefix = remaining[0]

    # New references and names each time, so nothing clashes
    tag = uuid.uuid4().hex[:4].upper()

    sample = (
        Path(__file__).resolve().parent / "data" / "sample" / file_name
    ).read_bytes()

    sample = sample.replace(
        ref_prefix.encode(), f"{ref_prefix[:3]}-{tag}-".encode()
    ).replace(
        name_prefix.encode(), f"Demo-Head {tag}-".encode()
    )

    return show_import_preview(
        f"{SAMPLE_PREFIX}{number}_{tag}.csv", sample
    )


# The preferred layout for partner files: column, needed?, format, example.
PARTNER_SPEC = [
    ("household_ref", "Optional", "Your own unique reference. We create one if blank.", "ABC-001"),
    ("household_head_name", "Required", "Name of the head of household.", "Demo-Head 1"),
    ("district_name", "Required", "Malawi district name.", "Lilongwe"),
    ("village_name", "Recommended", "Village within the district. Blank or unrecognised goes to Unknown village.", "Chisomo"),
    ("household_members", "Required", "Whole number, 1 or more.", "5"),
    ("sleeping_spaces", "Required", "Whole number, 1 or more.", "3"),
    ("existing_nets", "Required", "Whole number of usable nets, 0 or more.", "1"),
    ("visit_date", "Recommended", "YYYY-MM-DD preferred; DD/MM/YYYY also accepted. The import date is used if blank.", "2026-11-20 (YYYY-MM-DD)"),
    ("fieldworker_code", "Optional", "Who collected the record. CSV001 is used if blank.", "FW-001"),
    ("latitude", "Optional", "Decimal degrees. Give both latitude and longitude, or neither.", "-13.9626"),
    ("longitude", "Optional", "Decimal degrees. Give both latitude and longitude, or neither.", "33.7741"),
]


@app.route("/import/spec/<any(template, notes):kind>.csv")
def import_spec(kind):

    output = io.StringIO()
    writer = csv.writer(output)

    if kind == "template":
        writer.writerow([column[0] for column in PARTNER_SPEC])
        filename = "partner_household_template.csv"
    else:
        writer.writerow(["Column", "Needed", "Format", "Example"])
        writer.writerows(PARTNER_SPEC)
        filename = "partner_household_format_notes.csv"

    return app.response_class(
        output.getvalue().encode("utf-8-sig"),
        mimetype="text/csv",
        headers={"Content-Disposition": f"attachment; filename={filename}"}
    )


@app.route("/reset-demo", methods=["POST"])
def reset_demo():

    if not DEMO_START_DB.exists():
        return redirect(url_for("home", reset="missing", _anchor="reset"))

    try:
        source = sqlite3.connect(DEMO_START_DB)
        target = get_db_connection()

        try:
            source.backup(target)
            prepare_database(target)
            target.commit()

        finally:
            source.close()
            target.close()


    except sqlite3.Error:
        app.logger.exception("Demo database reset failed")
        return redirect(url_for("home", reset="failed", _anchor="reset"))

    return redirect(url_for("home", reset="done", _anchor="reset"))


@app.context_processor
def inject_partner_spec():
    return {"partner_spec": PARTNER_SPEC}


@app.route("/import")
def import_data():
    return render_template(
        "import_upload.html",
        samples_left=len(unused_samples()),
        errors=[]
    )


@app.route("/import/preview", methods=["POST"])
def import_preview():

    uploaded_file = request.files.get("csv_file")
    file_type = request.form.get("file_type", "")

    errors = []

    if file_type != "household_registration":
        errors.append(
            "This import type is not currently supported."
        )

    if not uploaded_file or not uploaded_file.filename:
        errors.append("Please choose a CSV file.")

    elif not uploaded_file.filename.lower().endswith(".csv"):
        errors.append(
            "Please choose a file with a .csv extension."
        )

    if errors:
        return render_template(
            "import_upload.html",
            errors=errors
        )

    filename = uploaded_file.filename.strip()
    file_content = uploaded_file.read()

    if not file_content:
        return render_template(
            "import_upload.html",
            errors=["The selected file is empty."]
        )

    if len(file_content) > 10 * 1024 * 1024:
        return render_template(
            "import_upload.html",
            errors=[
                "The file is too large. Maximum size is 10 MB."
            ]
        )

    return show_import_preview(filename, file_content)


def show_import_preview(filename, file_content):

    upload_id = uuid.uuid4().hex
    upload_path = UPLOAD_FOLDER / f"{upload_id}.csv"
    upload_path.write_bytes(file_content)

    conn = get_db_connection()

    try:
        preview = preview_household_csv(
            file_content,
            conn
        )

    except Exception as error:
        upload_path.unlink(missing_ok=True)

        return render_template(
            "import_upload.html",
            errors=[str(error)]
        )

    finally:
        conn.close()

    return render_template(
        "import_preview.html",
        preview=preview,
        upload_id=upload_id,
        filename=filename,
        error=None
    )


@app.route("/import/confirm", methods=["POST"])
def import_confirm():

    upload_id = request.form.get("upload_id", "")
    filename = request.form.get("filename", "").strip()

    if not valid_upload_id(upload_id):
        return "Invalid upload reference.", 400

    upload_path = UPLOAD_FOLDER / f"{upload_id}.csv"

    if not upload_path.exists():
        return (
            "The uploaded file could not be found. "
            "Please upload it again.",
            404
        )

    file_content = upload_path.read_bytes()

    selected_mappings = {
        field: request.form.get(
            f"mapping_{field}",
            ""
        ).strip()
        for field in STANDARD_FIELDS
    }

    conn = get_db_connection()

    try:
        preview = preview_household_csv(
            file_content,
            conn,
            selected_mappings
        )

    except Exception as error:
        return render_template(
            "import_preview.html",
            preview={
                "headers": [],
                "mapping_fields": [],
                "unmapped_headers": [],
                "issues": [str(error)],
                "ready": False,
                "record_count": 0,
            },
            upload_id=upload_id,
            filename=filename,
            error=str(error)
        )

    finally:
        conn.close()

    if not preview["ready"]:
        return render_template(
            "import_preview.html",
            preview=preview,
            upload_id=upload_id,
            filename=filename,
            error=(
                "Please resolve the mapping issues "
                "before reviewing the records."
            )
        )

    try:
        review = prepare_household_review(
            file_content,
            selected_mappings
        )

    except Exception as error:
        return render_template(
            "import_preview.html",
            preview=preview,
            upload_id=upload_id,
            filename=filename,
            error=str(error)
        )

    return render_template(
        "import_review.html",
        review=review,
        upload_id=upload_id,
        filename=filename,
        selected_mappings=selected_mappings
    )


@app.route("/import/review", methods=["POST"])
def import_recheck():

    upload_id = request.form.get("upload_id", "")
    filename = request.form.get("filename", "").strip()

    if not valid_upload_id(upload_id):
        return "Invalid upload reference.", 400

    upload_path = UPLOAD_FOLDER / f"{upload_id}.csv"

    if not upload_path.exists():
        return "The uploaded file could not be found.", 404

    file_content = upload_path.read_bytes()

    selected_mappings = {
        field: request.form.get(
            f"mapping_{field}",
            ""
        ).strip()
        for field in STANDARD_FIELDS
    }

    corrections = {
        key: value.strip()
        for key, value in request.form.items()
        if key.startswith("row_")
    }

    try:
        review = prepare_household_review(
            file_content,
            selected_mappings,
            corrections
        )

    except Exception as error:
        return f"Could not refresh review: {error}", 400

    return render_template(
        "import_review.html",
        review=review,
        upload_id=upload_id,
        filename=filename,
        selected_mappings=selected_mappings
    )


@app.route("/import/execute", methods=["POST"])
def import_execute():

    upload_id = request.form.get("upload_id", "")
    filename = request.form.get("filename", "").strip()

    if not valid_upload_id(upload_id):
        return "Invalid upload reference.", 400

    upload_path = UPLOAD_FOLDER / f"{upload_id}.csv"

    if not upload_path.exists():
        return (
            "The uploaded file could not be found. "
            "Please upload it again.",
            404
        )

    file_content = upload_path.read_bytes()

    selected_mappings = {
        field: request.form.get(
            f"mapping_{field}",
            ""
        ).strip()
        for field in STANDARD_FIELDS
    }

    # Collect any changes made in the review grid.
    corrections = {}

    for key, value in request.form.items():
        if key.startswith("row_"):
            corrections[key] = value.strip()

    try:
        result = execute_household_review(
            file_content,
            filename,
            selected_mappings,
            corrections
        )

    except ValueError as error:
        # Rebuild the review from the uploaded file so the
        # administrator can correct any remaining problems.
        review = prepare_household_review(
            file_content,
            selected_mappings,
            corrections
        )

        return render_template(
            "import_review.html",
            review=review,
            upload_id=upload_id,
            filename=filename,
            selected_mappings=selected_mappings,
            error=str(error)
        )

    except Exception as error:
        return render_template(
            "import_review.html",
            review=prepare_household_review(
                file_content,
                selected_mappings,
                corrections
            ),
            upload_id=upload_id,
            filename=filename,
            selected_mappings=selected_mappings,
            error=str(error)
        )

    # Delete the temporary CSV only after a successful commit.
    upload_path.unlink(missing_ok=True)

    return render_template(
        "import_complete.html",
        result=result
    )



# DQ


@app.route("/data-quality")
def data_quality():

    conn = get_db_connection()

    try:
        prepare_database(conn)

        return render_template(
            "data_quality.html",
            items=items_to_review(conn),
            no_head=households_without_head(conn),
            outside=households_outside_malawi(conn),
            done=request.args.get("done"),
            problem=request.args.get("problem")
        )

    finally:
        conn.close()


@app.route(
    "/data-quality/village/<int:item_id>/save",
    methods=["POST"]
)
def save_data_quality(item_id):

    conn = get_db_connection()

    try:
        prepare_database(conn)

        message = resolve_item(
            conn,
            item_id,
            request.form.get("village_id", ""),
            request.form.get("new_village", ""),
            request.form.get("remember") == "1"
        )

        return redirect(url_for("data_quality", done=message))

    except ValueError as error:
        conn.rollback()
        return redirect(url_for("data_quality", problem=str(error)))

    finally:
        conn.close()


@app.route("/data-quality/location/<int:household_id>/save", methods=["POST"])
def save_household_location(household_id):

    conn = get_db_connection()

    try:
        message = save_location(
            conn,
            household_id,
            request.form.get("latitude", ""),
            request.form.get("longitude", "")
        )

        return redirect(url_for("data_quality", done=message))

    except ValueError as error:
        return redirect(url_for("data_quality", problem=str(error)))

    finally:
        conn.close()


@app.route("/data-quality/head/<int:household_id>/save", methods=["POST"])
def save_head(household_id):

    conn = get_db_connection()

    try:
        message = save_head_name(
            conn,
            household_id,
            request.form.get("household_head_name", "")
        )

        return redirect(url_for("data_quality", done=message))

    except ValueError as error:
        return redirect(url_for("data_quality", problem=str(error)))

    finally:
        conn.close()



# Programme reports


@app.route("/reports")
def reports():

    conn = get_db_connection()

    try:

        rows = conn.execute("""
            SELECT
                d.district_id,
                d.district_name,
                h.household_id,
                h.visit_date,
                h.sleeping_spaces,
                h.existing_nets,
                fd.first_distribution_date

            FROM district d

            LEFT JOIN village v
                ON d.district_id = v.district_id

            LEFT JOIN household h
                ON v.village_id = h.village_id

            LEFT JOIN (
                SELECT
                    household_id,
                    MIN(distribution_date) AS first_distribution_date
                FROM distribution
                GROUP BY household_id
            ) fd
                ON h.household_id = fd.household_id

            ORDER BY d.district_name, h.household_id

        """).fetchall()

    finally:
        conn.close()

    # Prepare one report record per district.
    district_data = {}

    for row in rows:

        district_id = row["district_id"]

        if district_id not in district_data:

            district_data[district_id] = {
                "district_id": district_id,
                "district_name": row["district_name"],
                "registered": 0,
                "distributed": 0,
                "awaiting": 0,
                "covered": 0,
                "short_wait": 0,
                "medium_wait": 0,
                "long_wait": 0,
                "longest_waiting": 0,
                "waiting_days": []
            }

        if row["household_id"] is None:
            continue

        district = district_data[district_id]

        district["registered"] += 1

        distribution_date = row["first_distribution_date"]

        if not distribution_date:

            # Enough nets already: not part of the waiting list
            if row["existing_nets"] >= row["sleeping_spaces"]:
                district["covered"] += 1

            else:
                try:
                    waited = (
                        date.today()
                        - date.fromisoformat(row["visit_date"])
                    ).days

                    district["longest_waiting"] = max(
                        district["longest_waiting"], waited
                    )

                    band = (
                        "short_wait" if waited <= 90 else
                        "medium_wait" if waited <= 180 else
                        "long_wait"
                    )
                    district[band] += 1

                except (ValueError, TypeError):
                    pass

        if distribution_date:

            district["distributed"] += 1

            try:
                registration = date.fromisoformat(row["visit_date"])
                delivery = date.fromisoformat(distribution_date)

                days_waiting = (delivery - registration).days

                if days_waiting >= 0:
                    district["waiting_days"].append(days_waiting)

            except (ValueError, TypeError):
                pass

    # Calculate district-level statistics.
    report_data = []

    for district in district_data.values():

        district["awaiting"] = (
            district["registered"]
            - district["distributed"]
            - district["covered"]
        )

        days = district["waiting_days"]

        if days:

            sorted_days = sorted(days)
            count = len(sorted_days)

            if count % 2:
                median = sorted_days[count // 2]
            else:
                median = (
                    sorted_days[count // 2 - 1]
                    + sorted_days[count // 2]
                ) / 2

            district["mean_days"] = round(sum(days) / count, 1)
            district["median_days"] = round(median, 1)

            district["p10_days"] = round(
                calculate_percentile(days, 0.10), 1
            )

            district["p90_days"] = round(
                calculate_percentile(days, 0.90), 1
            )

            district["waiting_households"] = count
            district["min_days"] = sorted_days[0]
            district["max_days"] = sorted_days[-1]

        else:

            district["min_days"] = None
            district["max_days"] = None

            district["mean_days"] = None
            district["median_days"] = None
            district["p10_days"] = None
            district["p90_days"] = None
            district["waiting_households"] = 0

        # The individual waiting-day list is no longer needed.
        del district["waiting_days"]

        report_data.append(district)

    # Most urgent first: the longest anyone is still waiting. Districts with nobody waiting go to the bottom.
    report_data.sort(
        key=lambda x: (
            not x["awaiting"],
            -x["longest_waiting"],
            x["district_name"]
        )
    )

    # Overall programme figures.
    total_registered = sum(
        d["registered"] for d in report_data
    )

    total_distributed = sum(
        d["distributed"] for d in report_data
    )

    total_covered = sum(d["covered"] for d in report_data)

    total_awaiting = (
        total_registered - total_distributed - total_covered
    )

    # Longest waits first
    waiting_list = sorted(
        (d for d in report_data if d["awaiting"]),
        key=lambda x: (
            -x["long_wait"], -x["awaiting"], x["district_name"]
        )
    )

    return render_template(
        "reports.html",
        districts=report_data,
        total_registered=total_registered,
        total_distributed=total_distributed,
        total_awaiting=total_awaiting,
        total_covered=total_covered,
        waiting_list=waiting_list
    )


@app.route("/follow-up")
def follow_up():

    conn = get_db_connection()

    try:
        # One row per household that has received nets.
        # The 9-month visit is due 9 months after the first delivery.
        rows = conn.execute("""
            SELECT
                h.household_id,
                h.household_ref,
                h.household_head_name,
                v.village_name,
                d.district_name,
                x.nets,
                DATE(x.first_date, '+9 months') AS due_date,
                m.monitoring_id
            FROM (
                SELECT
                    household_id,
                    MIN(distribution_date) AS first_date,
                    SUM(nets_distributed) AS nets
                FROM distribution
                GROUP BY household_id
            ) x
            JOIN household h ON h.household_id = x.household_id
            JOIN village v ON v.village_id = h.village_id
            JOIN district d ON d.district_id = v.district_id
            LEFT JOIN household_net_monitoring m
                ON m.household_id = h.household_id
                AND m.visit_month = 9
            ORDER BY due_date, d.district_name, v.village_name
        """).fetchall()

        monitoring_rows = conn.execute("""
            SELECT
                household_id,
                nets_distributed,
                nets_hung_good,
                nets_hung_damaged,
                nets_present_not_hung,
                nets_unusable,
                nets_missing
            FROM household_net_monitoring
            WHERE visit_month = 9
        """).fetchall()

    finally:
        conn.close()

    def percentage(part, whole):
        return round(part / whole * 100, 1) if whole > 0 else 0

    today = date.today()
    outstanding = []
    months = {}
    counts = dict.fromkeys(
        ["overdue", "next_30", "next_90", "later", "completed"], 0
    )
    planner = {}

    for row in rows:

        due = date.fromisoformat(row["due_date"])
        days = (due - today).days

        month = months.setdefault(
            row["due_date"][:7],
            {"completed": 0, "overdue": 0, "scheduled": 0}
        )

        if row["monitoring_id"] is not None:
            counts["completed"] += 1
            month["completed"] += 1
            continue

        month["overdue" if days < 0 else "scheduled"] += 1

        counts[
            "overdue" if days < 0 else
            "next_30" if days <= 30 else
            "next_90" if days <= 90 else
            "later"
        ] += 1

        outstanding.append({
            "due": due.strftime("%d %b %Y"),
            "days": days,
            "district": row["district_name"],
            "village": row["village_name"],
            "ref": row["household_ref"],
            "head": row["household_head_name"] or "",
            "nets": row["nets"]
        })

        # District planner: overdue and the next three months
        if days <= 90:
            cell = planner.setdefault(row["district_name"], [0, 0, 0, 0])
            cell[
                0 if days < 0 else
                1 if days <= 30 else
                2 if days <= 60 else
                3
            ] += 1

    planner_rows = sorted(
        planner.items(),
        key=lambda x: (-x[1][0], -x[1][1], -sum(x[1]), x[0])
    )

    month_keys = sorted(months)

    timeline = {
        "labels": [
            date.fromisoformat(m + "-01").strftime("%b %Y")
            for m in month_keys
        ],
        **{
            key: [months[m][key] for m in month_keys]
            for key in ["completed", "overdue", "scheduled"]
        }
    }


    # 9-month monitoring visits


    statuses = [
        "nets_hung_good",
        "nets_hung_damaged",
        "nets_present_not_hung",
        "nets_unusable",
        "nets_missing"
    ]

    household_district = {
        row["household_id"]: row["district_name"]
        for row in rows
    }

    def empty_group():
        return dict.fromkeys(["visits", "nets"] + statuses, 0)

    monitoring = empty_group()
    monitoring["all_hung"] = 0
    monitoring_districts = {}

    for row in monitoring_rows:

        name = household_district.get(row["household_id"])

        if name is None:
            continue

        group = monitoring_districts.setdefault(name, empty_group())

        for target in (monitoring, group):
            target["visits"] += 1
            target["nets"] += row["nets_distributed"]

            for status in statuses:
                target[status] += row[status]

        hung = row["nets_hung_good"] + row["nets_hung_damaged"]

        if row["nets_distributed"] and hung == row["nets_distributed"]:
            monitoring["all_hung"] += 1

    monitoring["hung"] = (
        monitoring["nets_hung_good"] + monitoring["nets_hung_damaged"]
    )
    monitoring["hung_pct"] = percentage(
        monitoring["hung"], monitoring["nets"]
    )
    monitoring["all_hung_pct"] = percentage(
        monitoring["all_hung"], monitoring["visits"]
    )

    # Lowest proportion of nets hung first
    district_monitoring = sorted(
        (
            {"district_name": name, **group}
            for name, group in monitoring_districts.items()
            if group["nets"] > 0
        ),
        key=lambda x: (
            (x["nets_hung_good"] + x["nets_hung_damaged"]) / x["nets"],
            x["district_name"]
        )
    )

    return render_template(
        "follow_up.html",
        counts=counts,
        outstanding=outstanding,
        planner_rows=planner_rows,
        monitoring=monitoring,
        chart_data={
            "timeline": timeline,
            "outstanding": outstanding,
            "monitoring": monitoring,
            "monitoringDistricts": district_monitoring
        }
    )


@app.route("/household-coverage")
def household_coverage():

    # Load Malawi district reference data

    output_dir = (
        Path(__file__).resolve().parent
        / "data" / "gis" / "outputs"
    )

    population_file = (
        output_dir / "malawi_district_population.csv"
    )

    prevalence_file = (
        output_dir / "malawi_district_prevalence.csv"
    )

    def load_district_csv(file_path):

        if not file_path.exists():
            raise FileNotFoundError(
                f"Dashboard reference file not found: {file_path}"
            )

        records = {}

        with open(
            file_path,
            "r",
            encoding="utf-8-sig",
            newline=""
        ) as file:

            reader = csv.DictReader(file)

            for row in reader:

                code = (row.get("district_code") or "").strip()

                if code:
                    records[code] = row

        return records

    population_data = load_district_csv(population_file)
    prevalence_data = load_district_csv(prevalence_file)

    def to_number(value, default=0):

        try:
            if value is None or str(value).strip() == "":
                return default

            return float(value)

        except (ValueError, TypeError):
            return default


    # Load household and distribution data


    conn = get_db_connection()

    try:

        household_rows = conn.execute("""
            SELECT
                h.household_id,
                h.household_members,
                h.sleeping_spaces,
                h.existing_nets,
                h.visit_date,

                v.village_id,
                v.village_name,

                d.district_id,
                d.district_name,
                d.district_code

            FROM household h

            JOIN village v
                ON h.village_id = v.village_id

            JOIN district d
                ON v.district_id = d.district_id

            ORDER BY
                d.district_name,
                v.village_name,
                h.household_id

        """).fetchall()

        distribution_rows = conn.execute("""
            SELECT
                household_id,
                distribution_date,
                nets_distributed
            FROM distribution
            ORDER BY distribution_date

        """).fetchall()

    finally:
        conn.close()


    # Initialise totals and chart groupings


    totals = {
        "households": 0,
        "people": 0,
        "sleeping_spaces": 0,
        "existing_nets": 0,
        "nets_distributed": 0,
        "distribution_events": 0,
        "households_without_nets": 0,
        "households_reached": 0,
        "households_covered": 0,
        "spaces_covered": 0,
        "people_with_access": 0,
        "baseline_net_gap": 0
    }

    district_data = {}
    village_data = {}
    monthly_registrations = {}


    # Prepare district reference records first.
    # This retains districts with no demo registrations.


    for code, population_row in population_data.items():

        prevalence_row = prevalence_data.get(code, {})

        prevalence = to_number(
            prevalence_row.get("prevalence_pct"),
            to_number(prevalence_row.get("prevalence")) * 100
        )

        district_data[code] = {
            "district_code": code,
            "district_name": (
                population_row.get("district") or code
            ),
            "region": population_row.get("region") or "",
            "population": to_number(
                population_row.get("population")
            ),
            "population_density": to_number(
                population_row.get("population_density")
            ),
            "prevalence_pct": round(prevalence, 2),
            "prevalence_lci": round(
                to_number(prevalence_row.get("prevalence_lci")) * 100,
                2
            ),
            "prevalence_uci": round(
                to_number(prevalence_row.get("prevalence_uci")) * 100,
                2
            ),
            "households": 0,
            "people": 0,
            "sleeping_spaces": 0,
            "existing_nets": 0,
            "nets_distributed": 0,
            "baseline_net_gap": 0,
            "households_without_nets": 0,
            "households_reached": 0,
            "spaces_covered": 0,
            "people_reached": 0,
            "households_covered": 0
        }


    # Process household records


    for row in household_rows:

        members = row["household_members"] or 0
        sleeping = row["sleeping_spaces"] or 0
        existing = row["existing_nets"] or 0

        # Baseline gap is calculated per household.
        # Excess nets in one household don't offset unmet need in another household.
        net_gap = max(0, sleeping - existing)

        totals["households"] += 1
        totals["people"] += members
        totals["sleeping_spaces"] += sleeping
        totals["existing_nets"] += existing
        totals["baseline_net_gap"] += net_gap

        if existing == 0:
            totals["households_without_nets"] += 1

        # Monthly registrations
        visit_date = str(row["visit_date"] or "").strip()

        if len(visit_date) >= 7:
            month = visit_date[:7]

            if month[:4].isdigit() and month[5:7].isdigit():
                monthly_registrations[month] = (
                    monthly_registrations.get(month, 0) + 1
                )

        # Match database district using district code
        code = str(row["district_code"] or "").strip()

        if code not in district_data:

            district_data[code] = {
                "district_code": code,
                "district_name": row["district_name"],
                "region": "",
                "population": 0,
                "population_density": 0,
                "prevalence_pct": 0,
                "prevalence_lci": 0,
                "prevalence_uci": 0,
                "households": 0,
                "people": 0,
                "sleeping_spaces": 0,
                "existing_nets": 0,
                "nets_distributed": 0,
                "baseline_net_gap": 0,
                "households_without_nets": 0,
                "households_reached": 0,
                "spaces_covered": 0,
                "people_reached": 0,
                "households_covered": 0
            }

        district = district_data[code]

        district["households"] += 1
        district["people"] += members
        district["sleeping_spaces"] += sleeping
        district["existing_nets"] += existing
        district["baseline_net_gap"] += net_gap

        if existing == 0:
            district["households_without_nets"] += 1

        # Village totals
        village_id = row["village_id"]

        if village_id not in village_data:

            village_data[village_id] = {
                "village_id": village_id,
                "village_name": row["village_name"],
                "district_id": row["district_id"],
                "district_name": row["district_name"],
                "households": 0,
                "people": 0,
                "sleeping_spaces": 0,
                "existing_nets": 0,
                "nets_distributed": 0,
                "baseline_net_gap": 0,
                "spaces_covered": 0
            }

        village = village_data[village_id]

        village["households"] += 1
        village["people"] += members
        village["sleeping_spaces"] += sleeping
        village["existing_nets"] += existing
        village["baseline_net_gap"] += net_gap


    # Process distribution records separately.
    # This avoids multiplying household totals through
    # a join where a household has multiple distributions.


    monthly_distributions = {}
    monthly_nets = {}

    distribution_by_household = {}

    for row in distribution_rows:

        household_id = row["household_id"]
        nets = row["nets_distributed"] or 0

        totals["nets_distributed"] += nets
        totals["distribution_events"] += 1

        distribution_by_household[household_id] = (
            distribution_by_household.get(household_id, 0) + nets
        )

        distribution_date = str(
            row["distribution_date"] or ""
        ).strip()

        if len(distribution_date) >= 7:

            month = distribution_date[:7]

            if month[:4].isdigit() and month[5:7].isdigit():

                monthly_distributions[month] = (
                    monthly_distributions.get(month, 0) + 1
                )

                monthly_nets[month] = (
                    monthly_nets.get(month, 0) + nets
                )

    totals["households_reached"] = len(distribution_by_household)

    # Add distributed net quantities to district and village totals.
    # The baseline net gap remains based on registration data.
    for row in household_rows:

        household_id = row["household_id"]
        distributed = distribution_by_household.get(household_id, 0)

        code = str(row["district_code"] or "").strip()
        village_id = row["village_id"]

        members = row["household_members"] or 0
        sleeping = row["sleeping_spaces"] or 0
        nets = (row["existing_nets"] or 0) + distributed

        # Capped per household, so spare nets in one home
        # do not count towards another home's need.
        covered = min(sleeping, nets)
        totals["spaces_covered"] += covered

        # Members are shared evenly across the household's
        # sleeping spaces; count those in covered spaces.
        if sleeping > 0:
            totals["people_with_access"] += members * covered / sleeping

        if code in district_data:
            district_data[code]["spaces_covered"] += covered

            if sleeping > 0:
                district_data[code]["people_reached"] += (
                    members * covered / sleeping
                )

        if village_id in village_data:
            village_data[village_id]["spaces_covered"] += covered
            district_data[code]["nets_distributed"] += distributed

        if household_id in distribution_by_household:

            if code in district_data:
                district_data[code]["households_reached"] += 1

        elif (row["existing_nets"] or 0) >= sleeping:

            totals["households_covered"] += 1

            if code in district_data:
                district_data[code]["households_covered"] += 1



    # Prepare sorted district and village lists


    districts = list(district_data.values())

    districts.sort(
        key=lambda x: (-x["households"], x["district_name"])
    )

    villages = list(village_data.values())

    for village in villages:
        village["spaces_to_cover"] = (
            village["sleeping_spaces"] - village["spaces_covered"]
        )

    # Greatest remaining need first
    villages.sort(
        key=lambda x: (
            -x["spaces_to_cover"],
            x["district_name"],
            x["village_name"]
        )
    )


    # Dashboard indicators


    totals["people_with_access"] = round(totals["people_with_access"])

    def percentage(part, whole):
        return round(part / whole * 100, 1) if whole > 0 else 0

    households_reached_pct = percentage(
        totals["households_reached"] + totals["households_covered"],
        totals["households"]
    )
    spaces_covered_pct = percentage(
        totals["spaces_covered"], totals["sleeping_spaces"]
    )
    people_access_pct = percentage(
        totals["people_with_access"], totals["people"]
    )


    # Chart data


    # District activity: only demo counts, no comparison
    # with Malawi's much larger population figures.
    activity_districts = sorted(
        districts,
        key=lambda x: (
            -(x["sleeping_spaces"] - x["spaces_covered"]),
            x["district_name"]
        )
    )

    empty_districts = sorted(
        d["district_name"] for d in districts if not d["households"]
        and d["district_name"] != "Area under National Administration"
    )
    activity_districts = [d for d in activity_districts if d["households"]]

    # Malawi context bubble chart:
    # X = population density
    # Y = estimated malaria prevalence
    # Bubble size = district population
    scatter_data = []

    max_population = max(
        [d["population"] for d in districts],
        default=0
    )

    for district in districts:

        # The lake area is not a district, so leave it off the chart.
        if (
            district["district_name"] != "Area under National Administration"
            and district["population"] > 0
            and district["population_density"] > 0
        ):

            bubble_size = (
                max(
                    5,
                    round(
                        district["population"]
                        / max_population * 22
                    )
                )
                if max_population else 5
            )

            scatter_data.append({
                "x": district["population_density"],
                "y": district["prevalence_pct"],
                "r": bubble_size,
                "district": district["district_name"],
                "region": district["region"],
                "population": district["population"],
                "people_reached": round(district["people_reached"]),
                "households_share": (
                    percentage(
                        district["households_reached"]
                        + district["households_covered"],
                        district["households"]
                    )
                    if district["households"] else None
                ),
                "prevalence_lci": district["prevalence_lci"],
                "prevalence_uci": district["prevalence_uci"]
            })

    # Monthly activity
    all_months = sorted(
        set(monthly_registrations)
        | set(monthly_distributions)
    )

    activity_data = {
        "labels": [
            date.fromisoformat(month + "-01").strftime("%b %Y")
            for month in all_months
        ],
        "registrations": [
            monthly_registrations.get(month, 0)
            for month in all_months
        ],
        "distributions": [
            monthly_distributions.get(month, 0)
            for month in all_months
        ],
        "nets": [
            monthly_nets.get(month, 0)
            for month in all_months
        ]
    }

    chart_data = {
        "districts": activity_districts,
        "scatter": scatter_data,
        "activity": activity_data
    }

    return render_template(
        "household_coverage.html",
        totals=totals,
        districts=districts,
        villages=villages,
        households_reached_pct=households_reached_pct,
        spaces_covered_pct=spaces_covered_pct,
        people_access_pct=people_access_pct,
        empty_districts=empty_districts,
        chart_data=chart_data
    )


# Malawi map


@app.route("/malawi")
def malawi_map():
    return render_template("malawi_map.html")


@app.route("/api/malawi/districts")
def malawi_districts():

    geojson_file = (
        Path(__file__).resolve().parent
        / "data" / "gis" / "outputs"
        / "malawi_districts.geojson"
    )

    with open(geojson_file, "r", encoding="utf-8-sig") as file:
        geojson = json.load(file)

    conn = get_db_connection()

    try:
        rows = conn.execute("""
            SELECT
                d.district_code,
                COUNT(*) AS households,
                SUM(MAX(
                    h.sleeping_spaces - h.existing_nets
                    - IFNULL(x.nets, 0), 0
                )) AS spaces_to_cover
            FROM household h
            JOIN village v ON v.village_id = h.village_id
            JOIN district d ON d.district_id = v.district_id
            LEFT JOIN (
                SELECT household_id, SUM(nets_distributed) AS nets
                FROM distribution
                GROUP BY household_id
            ) x ON x.household_id = h.household_id
            GROUP BY d.district_code
        """).fetchall()

    finally:
        conn.close()

    need = {row["district_code"]: row for row in rows}

    for feature in geojson["features"]:

        properties = feature["properties"]
        row = need.get(properties.get("district_code"))

        # None means no households registered yet
        properties["households"] = row["households"] if row else 0
        properties["spaces_to_cover"] = (
            row["spaces_to_cover"] if row else None
        )

    return jsonify(geojson)


if __name__ == "__main__":
    app.run(debug=True)
