import csv
import difflib
import hashlib
import io
import json
import re
import sys
import uuid
from datetime import date, datetime
from pathlib import Path

# Project paths

BASE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE_DIR))

from db import get_db_connection

CSV_FILE = (
    BASE_DIR
    / "data"
    / "sample"
    / "partner_01_household_registration.csv"
)



# Standard fields


STANDARD_FIELDS = [
    "household_ref",
    "household_head_name",
    "district_name",
    "village_name",
    "household_members",
    "sleeping_spaces",
    "existing_nets",
    "visit_date",
    "fieldworker_code",
    "latitude",
    "longitude",
]

# sample files
SAMPLE_PREFIX = "sample_partner_"

REQUIRED_FIELDS = [
    "household_head_name",
    "district_name",
    "household_members",
    "sleeping_spaces",
    "existing_nets",
]

OPTIONAL_FIELDS = [
    field for field in STANDARD_FIELDS
    if field not in REQUIRED_FIELDS
]

FIELD_LABELS = {
    "household_ref": "Household reference",
    "household_head_name": "Household head name",
    "district_name": "District name",
    "village_name": "Village name",
    "household_members": "Household members",
    "sleeping_spaces": "Sleeping spaces",
    "existing_nets": "Existing nets",
    "visit_date": "Visit date",
    "fieldworker_code": "Fieldworker code",
    "latitude": "Latitude",
    "longitude": "Longitude",
}

CORRECTION_TYPES = {
    "district_name": "district",
    "village_name": "village",
}



# Incoming heading suggestions


ALIASES = {
    "household_ref": [
        "household_ref",
        "household_reference",
        "household_id",
        "partner_household_ref",
        "hh_ref",
        "hh_id",
        "case_no",
    ],
    "household_head_name": [
        "household_head_name",
        "head_of_household",
        "household_head",
        "head_name",
        "name_of_household_head",
        "hh_head_name",
        "name",
    ],
    "district_name": [
        "district_name",
        "district",
        "districtname",
        "admin_district",
    ],
    "village_name": [
        "village_name",
        "village",
        "village_name_text",
        "community",
        "settlement",
    ],
    "household_members": [
        "household_members",
        "family_size",
        "household_size",
        "number_of_members",
        "members",
        "hh_members",
    ],
    "sleeping_spaces": [
        "sleeping_spaces",
        "sleeping_rooms",
        "number_of_sleeping_spaces",
        "sleeping_space_count",
        "rooms",
    ],
    "existing_nets": [
        "existing_nets",
        "nets_owned",
        "nets",
        "number_of_nets",
        "existing_net_count",
    ],
    "visit_date": [
        "visit_date",
        "registration_date",
        "date_registered",
        "date_of_visit",
        "date",
        "survey_day",
    ],
    "fieldworker_code": [
        "fieldworker_code",
        "fieldworker_id",
        "enumerator_code",
        "enumerator_id",
        "captured_by",
        "field_agent",
        "agent_code",
    ],
    "latitude": [
        "latitude",
        "lat",
        "gps_latitude",
    ],
    "longitude": [
        "longitude",
        "long",
        "lon",
        "lng",
        "gps_longitude",
        "gps_long",
    ],
}



# General cleaning and normalisation


def clean_text(value):

    if value is None:
        return None

    value = " ".join(str(value).strip().split())

    return value if value else None


def normalise_heading(value):

    value = clean_text(value)

    if value is None:
        return ""

    return "".join(
        character.casefold()
        for character in value
        if character.isalnum()
    )


def normalise_match(value, suffix=None):

    value = clean_text(value)

    if not value:
        return ""

    value = value.casefold()

    if suffix:
        value = re.sub(
            rf"[\s\W_]*{re.escape(suffix)}[\W_]*$",
            "",
            value,
            flags=re.IGNORECASE
        )

    # Ignore punctuation and spaces when comparing names.
    return "".join(
        character
        for character in value
        if character.isalnum()
    )


def parse_date(value):

    value = clean_text(value)

    if not value:
        return None

    formats = [
        "%Y-%m-%d",
        "%d/%m/%Y",
        "%d-%m-%Y",
        "%d.%m.%Y",
        "%m/%d/%Y",
    ]

    for date_format in formats:
        try:
            return datetime.strptime(
                value,
                date_format
            ).date().isoformat()
        except ValueError:
            continue

    return None


def read_day_first(original, converted):
    """True if only the layout of a date changed, read as day first."""

    for date_format in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y"):
        try:
            found = datetime.strptime(clean_text(original), date_format)
        except ValueError:
            continue
        return found.date().isoformat() == converted

    return False


def parse_integer(value):

    value = clean_text(value)

    if value is None:
        return None

    try:
        number = float(value)

        if not number.is_integer():
            return None

        return int(number)

    except (ValueError, TypeError):
        return None


def parse_coordinate(value):

    value = clean_text(value)

    if value is None:
        return None

    try:
        return float(value)
    except (ValueError, TypeError):
        return None



# File handling


def calculate_file_hash(file_content):

    return hashlib.sha256(file_content).hexdigest()


def decode_csv(file_content):

    try:
        return file_content.decode("utf-8-sig")
    except UnicodeDecodeError:
        return file_content.decode("cp1252", errors="replace")


def read_csv_content(file_content):

    if isinstance(file_content, str):
        file_content = file_content.encode("utf-8-sig")

    text = decode_csv(file_content)

    reader = csv.DictReader(io.StringIO(text))

    if not reader.fieldnames:
        raise ValueError("The CSV has no column headings.")

    headers = [
        clean_text(header)
        for header in reader.fieldnames
    ]

    if any(header is None for header in headers):
        raise ValueError(
            "The CSV contains a blank column heading."
        )

    normalised_headers = [
        normalise_heading(header)
        for header in headers
    ]

    if len(normalised_headers) != len(set(normalised_headers)):
        raise ValueError(
            "The CSV contains duplicate column headings."
        )

    records = []

    for incoming_row in reader:

        row = {}

        for original_header, clean_header in zip(
            reader.fieldnames,
            headers
        ):
            row[clean_header] = incoming_row.get(
                original_header
            )

        records.append(row)

    if not records:
        raise ValueError("The CSV contains no data rows.")

    return headers, records



# Database preparation


def add_column_if_missing(conn, table, column, definition):

    columns = [
        row["name"]
        for row in conn.execute(
            f"PRAGMA table_info({table})"
        ).fetchall()
    ]

    if column not in columns:
        conn.execute(
            f"ALTER TABLE {table} "
            f"ADD COLUMN {column} {definition}"
        )


def prepare_database(conn):

    add_column_if_missing(
        conn, "import_batch", "file_hash", "TEXT"
    )

    add_column_if_missing(
        conn, "import_batch", "import_reference", "TEXT"
    )

    add_column_if_missing(
        conn, "import_batch", "import_code", "TEXT"
    )

    conn.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS
        idx_import_batch_file_hash
        ON import_batch(file_hash)
        WHERE file_hash IS NOT NULL
    """)

    conn.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS
        idx_import_batch_reference
        ON import_batch(import_reference)
        WHERE import_reference IS NOT NULL
    """)

    staging_columns = {
        "household_head_name": "TEXT",
        "visit_date": "TEXT",
        "fieldworker_code": "TEXT",
        "latitude": "REAL",
        "longitude": "REAL",
    }

    #for column, definition in staging_columns.items():
    #    add_column_if_missing(
    #        conn,
    #        "staging_household",
    #        column,
    #        definition
    #    )

    # What the partner sent, and which CSV row it came from.
    add_column_if_missing(conn, "household", "reported_village", "TEXT")
    add_column_if_missing(conn, "household", "source_record_id", "INTEGER")

    # Heading alternatives live in field_mapping, so they can be
    # edited there. The built-in list only fills in missing ones.
    add_column_if_missing(
        conn, "field_mapping", "last_used", "TEXT"
    )

    for standard_field, aliases in ALIASES.items():
        for alias in aliases:
            conn.execute("""
                INSERT OR IGNORE INTO field_mapping (
                    standard_field, partner_field_name, is_active
                )
                VALUES (?, ?, 1)
            """, (standard_field, alias))

    # Earlier imports called this placeholder by another name.
    conn.execute(
        "UPDATE OR IGNORE village SET village_name = 'Unknown village' "
        "WHERE village_name = 'Un' || 'classified'"
    )

    conn.commit()



# Saved field mappings


def load_field_mappings(conn):

    rows = conn.execute("""
        SELECT standard_field, partner_field_name
        FROM field_mapping
        WHERE is_active = 1
        ORDER BY last_used IS NULL, last_used DESC, rowid
    """).fetchall()

    mappings = {}

    for row in rows:

        incoming = clean_text(row["partner_field_name"])
        standard = clean_text(row["standard_field"])

        if incoming and standard in STANDARD_FIELDS:
            mappings.setdefault(normalise_heading(incoming), standard)

    return mappings


def save_field_mappings(conn, selected_mappings):

    for standard_field, incoming_header in selected_mappings.items():

        if not incoming_header:
            continue

        conn.execute("""
            INSERT INTO field_mapping (
                standard_field,
                partner_field_name,
                is_active,
                last_used
            )
            VALUES (?, ?, 1, CURRENT_TIMESTAMP)
            ON CONFLICT(partner_field_name)
            DO UPDATE SET
                standard_field = excluded.standard_field,
                is_active = 1,
                last_used = CURRENT_TIMESTAMP
        """, (
            standard_field,
            incoming_header
        ))



# Suggest mappings


def suggest_mappings(headers, saved_mappings):

    suggestions = {}
    used_headers = set()

    normalised_lookup = {
        normalise_heading(header): header
        for header in headers
    }

    for standard_field in STANDARD_FIELDS:

        for normalised_header, saved_standard in saved_mappings.items():

            if saved_standard != standard_field:
                continue

            incoming = normalised_lookup.get(normalised_header)

            if incoming and incoming not in used_headers:
                suggestions[standard_field] = incoming
                used_headers.add(incoming)
                break

    for standard_field in STANDARD_FIELDS:

        if standard_field in suggestions:
            continue

        for alias in ALIASES.get(standard_field, []):

            incoming = normalised_lookup.get(
                normalise_heading(alias)
            )

            if incoming and incoming not in used_headers:
                suggestions[standard_field] = incoming
                used_headers.add(incoming)
                break

    return suggestions



# Preview a household CSV


def preview_household_csv(
    file_content,
    conn,
    selected_mappings=None
):

    headers, records = read_csv_content(file_content)

    prepare_database(conn)

    saved_mappings = load_field_mappings(conn)

    suggestions = suggest_mappings(
        headers,
        saved_mappings
    )

    selected_mappings = selected_mappings or suggestions

    mapping_fields = []
    issues = []
    used_headers = {}

    for standard_field in STANDARD_FIELDS:

        incoming = selected_mappings.get(
            standard_field,
            ""
        )

        if incoming and incoming not in headers:
            issues.append(
                f"Selected CSV column '{incoming}' "
                f"does not exist in this file."
            )
            incoming = ""

        if incoming:

            if incoming in used_headers:
                issues.append(
                    f"The CSV column '{incoming}' has been "
                    f"selected for more than one field."
                )
            else:
                used_headers[incoming] = standard_field

        mapping_fields.append({
            "standard": standard_field,
            "label": FIELD_LABELS[standard_field],
            "incoming": incoming,
            "required": standard_field in REQUIRED_FIELDS,
        })

    missing_fields = [
        FIELD_LABELS[field]
        for field in REQUIRED_FIELDS
        if not selected_mappings.get(field)
    ]

    if missing_fields:
        issues.append(
            "Please map these required fields: "
            + ", ".join(missing_fields)
        )

    unmapped_headers = [
        header for header in headers
        if header not in used_headers
    ]

    return {
        "headers": headers,
        "mapping_fields": mapping_fields,
        "selected_mappings": selected_mappings,
        "unmapped_headers": unmapped_headers,
        "missing_fields": missing_fields,
        "record_count": len(records),
        "issues": issues,
        "ready": len(issues) == 0,
    }



# Map incoming rows


def map_incoming_fields(row, selected_mappings):

    household = {
        field: None
        for field in STANDARD_FIELDS
    }

    for standard_field, incoming_header in selected_mappings.items():

        if incoming_header:
            household[standard_field] = row.get(
                incoming_header
            )

    return household



# Load approved corrections


def load_corrections(conn):

    rows = conn.execute("""
        SELECT field_type, incoming_value, correct_value
        FROM correction_lookup
        WHERE is_active = 1
    """).fetchall()

    corrections = {}

    for row in rows:

        incoming = clean_text(row["incoming_value"])
        correct = clean_text(row["correct_value"])

        if not incoming or not correct:
            continue

        key = (
            row["field_type"].lower(),
            normalise_match(incoming)
        )

        corrections[key] = correct

    return corrections


def apply_correction(value, field_type, corrections):

    value = clean_text(value)

    if value is None:
        return None, False

    key = (
        field_type,
        normalise_match(value)
    )

    corrected_value = corrections.get(key)

    if corrected_value is not None:
        return clean_text(corrected_value), (
            normalise_match(corrected_value)
            != normalise_match(value)
        )

    return value, False



# Resolve district and village


def resolve_district(conn, incoming_name):

    incoming_key = normalise_match(
        incoming_name,
        "district"
    )

    if not incoming_key:
        return None, None

    matches = []

    for row in conn.execute("""
        SELECT district_id, district_name
        FROM district
    """).fetchall():

        if normalise_match(
            row["district_name"],
            "district"
        ) == incoming_key:
            matches.append(row)

    if len(matches) == 1:
        return matches[0], None

    if len(matches) > 1:
        return None, "District name matches more than one reference record."

    return None, "District could not be matched."


VILLAGE_SUFFIXES = ("village", "community", "settlement")


def village_key(value):
    """Name without a trailing 'village', 'community' or 'settlement'."""

    text = (clean_text(value) or "").casefold()

    text = re.sub(
        rf"[\s\W_]+(?:{'|'.join(VILLAGE_SUFFIXES)})[\W_]*$",
        "",
        text
    )

    return normalise_match(text)


def district_villages(conn, district_id):

    return conn.execute("""
        SELECT village_id, village_name
        FROM village
        WHERE district_id = ?
    """, (district_id,)).fetchall()


def resolve_village(conn, incoming_name, district_id):

    if not normalise_match(incoming_name):
        return None, None

    villages = district_villages(conn, district_id)

    # Exact name first, then ignoring the suffixes.
    for key in (normalise_match, village_key):

        matches = [
            row for row in villages
            if key(row["village_name"]) == key(incoming_name)
        ]

        if len(matches) == 1:
            return matches[0], None

        if len(matches) > 1:
            return None, "Village name matches more than one village in this district."

    return None, "Village could not be matched in the selected district."


def suggest_villages(conn, incoming_name, district_id, limit=3):
    """Closest spellings in the district, best first."""

    wanted = village_key(incoming_name)

    if not wanted:
        return []

    scored = sorted(
        (
            (
                difflib.SequenceMatcher(
                    None, wanted, village_key(row["village_name"])
                ).ratio(),
                row["village_name"]
            )
            for row in district_villages(conn, district_id)
            if row["village_name"] != "Unknown village"
        ),
        key=lambda x: (-x[0], x[1])
    )

    return [name for score, name in scored if score >= 0.75][:limit]


def save_village_corrections(conn, review_rows):
    """Remember villages the user picked for unrecognised spellings."""

    for row in review_rows:

        original = clean_text(row["original_values"]["village_name"])
        chosen = row["values"]["village_name"]

        if (
            not original
            or row["village_id"] is None
            or chosen == "Unknown village"
            or village_key(original) == village_key(chosen)
            or not row["village_unmatched"]
        ):
            continue

        conn.execute("""
            INSERT INTO correction_lookup (
                field_type, incoming_value, correct_value, is_active
            )
            VALUES ('village', ?, ?, 1)
            ON CONFLICT(field_type, incoming_value)
            DO UPDATE SET
                correct_value = excluded.correct_value,
                is_active = 1
        """, (original, chosen))



# Check for possible duplicates


def check_duplicate(conn, household, village_id):

    household_ref = clean_text(
        household["household_ref"]
    )

    if household_ref:

        existing_ref = conn.execute("""
            SELECT household_id
            FROM household
            WHERE household_ref = ?
        """, (household_ref,)).fetchone()

        if existing_ref:
            return "Household reference already exists."

    name_key = normalise_match(
        household["household_head_name"]
    )

    if not name_key:
        return None

    existing_households = conn.execute("""
        SELECT household_head_name
        FROM household
        WHERE village_id = ?
    """, (village_id,)).fetchall()

    for existing in existing_households:

        if normalise_match(
            existing["household_head_name"]
        ) == name_key:
            return (
                "Possible duplicate: the same household head "
                "name already exists in this village."
            )

    return None



# Validate one incoming household


def validate_household(conn, household, corrections):

    issues = []
    adjustments = []
    was_corrected = False

    # Clean text without changing personal name capitalisation.
    for field in STANDARD_FIELDS:
        household[field] = clean_text(
            household[field]
        )

    # Apply saved district and village corrections.
    for field, correction_type in CORRECTION_TYPES.items():

        if correction_type == "village":
            continue

        original_value = household[field]

        household[field], corrected = apply_correction(
            household[field],
            correction_type,
            corrections
        )

        if corrected:
            adjustments.append({
                "field": field,
                "label": FIELD_LABELS[field],
                "original": original_value,
                "corrected": household[field],
                "reason": "Saved correction"
            })
            was_corrected = True

    # Default missing fieldworker code.
    if not household["fieldworker_code"]:
        household["fieldworker_code"] = "CSV001"

        adjustments.append({
            "field": "fieldworker_code",
            "label": FIELD_LABELS["fieldworker_code"],
            "original": "",
            "corrected": "CSV001",
            "reason": "Default fieldworker code"
        })

        was_corrected = True

    # Required text fields.
    if not household["village_name"]:
        household["village_name"] = "Unknown village"
        adjustments.append({
            "field": "village_name",
            "label": FIELD_LABELS["village_name"],
            "original": "",
            "corrected": "Unknown village",
            "reason": "Village not supplied"
        })
        was_corrected = True

    for field in (
        "household_head_name",
        "district_name",
    ):
        if not household[field]:
            issues.append(
                f"{FIELD_LABELS[field]} is missing."
            )

    # Required numeric fields.
    numeric_values = {}

    for field, minimum in (
        ("household_members", 1),
        ("sleeping_spaces", 1),
        ("existing_nets", 0),
    ):

        value = parse_integer(household[field])

        if value is None:
            issues.append(
                f"{FIELD_LABELS[field]} must be a whole number."
            )
        elif value < minimum:
            issues.append(
                f"{FIELD_LABELS[field]} must be at least {minimum}."
            )

        numeric_values[field] = value

    # Default a missing visit date to today's date.
    original_visit_date = household["visit_date"]

    if not original_visit_date:

        visit_date = date.today().isoformat()
        household["visit_date"] = visit_date

        adjustments.append({
            "field": "visit_date",
            "label": FIELD_LABELS["visit_date"],
            "original": "",
            "corrected": visit_date,
            "reason": "Missing date defaulted to today's date"
        })

        was_corrected = True

    else:
        visit_date = parse_date(original_visit_date)

        if visit_date is None:
            issues.append(
                "Visit date is not in a recognised date format."
            )
        elif visit_date != original_visit_date:
            adjustments.append({
                "field": "visit_date",
                "label": FIELD_LABELS["visit_date"],
                "original": original_visit_date,
                "corrected": visit_date,
                "reason": "Date standardised"
            })

            household["visit_date"] = visit_date
            was_corrected = True

    # Coordinates are optional, but must be supplied as a pair.
    latitude = parse_coordinate(household["latitude"])
    longitude = parse_coordinate(household["longitude"])

    if bool(household["latitude"]) != bool(household["longitude"]):
        issues.append(
            "Latitude and longitude must either both be supplied or both be blank."
        )

    if household["latitude"] and latitude is None:
        issues.append("Latitude is not a valid number.")

    if household["longitude"] and longitude is None:
        issues.append("Longitude is not a valid number.")

    if latitude is not None and not -90 <= latitude <= 90:
        issues.append("Latitude must be between -90 and 90.")

    if longitude is not None and not -180 <= longitude <= 180:
        issues.append("Longitude must be between -180 and 180.")

    # Resolve district against reference data.
    district = None
    village = None

    if household["district_name"]:

        original_district = household["district_name"]

        district, district_issue = resolve_district(
            conn,
            household["district_name"]
        )

        if district_issue:
            issues.append(district_issue)

        else:
            canonical_district = district["district_name"]

            if canonical_district != original_district:
                adjustments.append({
                    "field": "district_name",
                    "label": FIELD_LABELS["district_name"],
                    "original": original_district,
                    "corrected": canonical_district,
                    "reason": "Matched reference district"
                })

                was_corrected = True

            household["district_name"] = canonical_district

    # Resolve village within the matched district.
    if household["village_name"] and district:

        original_village = household["village_name"]

        village, village_issue = resolve_village(
            conn,
            household["village_name"],
            district["district_id"]
        )

        if village_issue:

            corrected_name, corrected = apply_correction(
                original_village, "village", corrections
            )

            if corrected:
                match, match_issue = resolve_village(
                    conn, corrected_name, district["district_id"]
                )

                if match:
                    village, village_issue = match, None

        if village_issue:

            # An unmatched village is assigned to the
            # Unknown village village within its district.
            # The actual reference record is created only
            # during the final import transaction.
            if village_issue == (
                "Village could not be matched in the selected district."
            ):

                household["village_name"] = "Unknown village"

                village = {
                    "village_id": None,
                    "village_name": "Unknown village"
                }

                if original_village.casefold() != "unknown village":
                    adjustments.append({
                        "field": "village_name",
                        "label": FIELD_LABELS["village_name"],
                        "original": original_village,
                        "corrected": "Unknown village",
                        "reason": "Village not found in this district"
                    })
                    was_corrected = True

            else:
                issues.append(village_issue)

        else:
            canonical_village = village["village_name"]

            if canonical_village != original_village:
                adjustments.append({
                    "field": "village_name",
                    "label": FIELD_LABELS["village_name"],
                    "original": original_village,
                    "corrected": canonical_village,
                    "reason": "Matched reference village"
                })

                was_corrected = True

            household["village_name"] = canonical_village

    # Check possible duplicates only when an actual village
    # reference record has been matched.
    if village and village["village_id"] is not None:

        duplicate_issue = check_duplicate(
            conn,
            household,
            village["village_id"]
        )

        if duplicate_issue:
            issues.append(duplicate_issue)

    return {
        "issues": issues,
        "adjustments": adjustments,
        "district": district,
        "village": village,
        "numeric_values": numeric_values,
        "visit_date": visit_date,
        "latitude": latitude,
        "longitude": longitude,
        "was_corrected": was_corrected,
    }



# Save a record for later Data Quality review


def save_staging_record(
    conn,
    raw_record_id,
    household,
    validation,
):

    correction_status = (
        "AUTO_CORRECTED"
        if validation["was_corrected"]
        else "UNCHANGED"
    )

    conn.execute("""
        INSERT INTO staging_household (
            raw_record_id,
            partner_household_ref,
            district_name,
            village_name,
            household_members,
            sleeping_spaces,
            existing_nets,
            registration_date,
            enumerator_code,
            household_head_name,
            visit_date,
            fieldworker_code,
            latitude,
            longitude,
            correction_status,
            validation_status,
            issues
        )
        VALUES (
            ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
        )
    """, (
        raw_record_id,
        household["household_ref"],
        household["district_name"],
        household["village_name"],
        household["household_members"],
        household["sleeping_spaces"],
        household["existing_nets"],
        household["visit_date"],
        household["fieldworker_code"],
        household["household_head_name"],
        household["visit_date"],
        household["fieldworker_code"],
        validation["latitude"],
        validation["longitude"],
        correction_status,
        "REVIEW",
        "; ".join(validation["issues"]),
    ))



# Insert a valid household into the main table


def insert_household(conn, household, validation):

    cursor = conn.execute("""
        INSERT INTO household (
            household_ref,
            village_id,
            household_members,
            sleeping_spaces,
            existing_nets,
            fieldworker_code,
            visit_date,
            household_head_name,
            latitude,
            longitude
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        household["household_ref"] or "TEMP",
        validation["village"]["village_id"],
        validation["numeric_values"]["household_members"],
        validation["numeric_values"]["sleeping_spaces"],
        validation["numeric_values"]["existing_nets"],
        household["fieldworker_code"],
        validation["visit_date"],
        household["household_head_name"],
        validation["latitude"],
        validation["longitude"],
    ))

    household_id = cursor.lastrowid

    # Generate the standard reference if one wasn't supplied.
    if not household["household_ref"]:
        household_ref = f"HH-{household_id:06d}"

        conn.execute("""
            UPDATE household
            SET household_ref = ?
            WHERE household_id = ?
        """, (household_ref, household_id))

    return household_id



# Build the household review


def describe_row(row, district_name):
    """Plain-English review notes, and which boxes they refer to."""

    short = {
        "household_ref": "Reference",
        "household_head_name": "Head name",
        "district_name": "District",
        "village_name": "Village",
        "household_members": "Members",
        "sleeping_spaces": "Sleeping spaces",
        "existing_nets": "Existing nets",
        "visit_date": "Visit date",
        "fieldworker_code": "Fieldworker",
        "latitude": "Latitude",
        "longitude": "Longitude",
    }

    original = {
        field: clean_text(value)
        for field, value in row["original_values"].items()
    }
    current = row["values"]
    problems = []
    fixes = []
    problem_fields = set()

    for issue in row["issues"]:

        text = issue

        if issue.startswith("Latitude and longitude"):
            fields = ["latitude", "longitude"]
        elif issue.startswith("Possible duplicate"):
            fields = ["household_head_name", "village_name"]
        elif issue.startswith("Household reference"):
            fields = ["household_ref"]
        elif issue.startswith("Village"):
            fields = ["village_name"]
        elif issue.startswith("District"):
            fields = ["district_name"]
        else:
            fields = [
                field for field, label in FIELD_LABELS.items()
                if issue.startswith(label)
            ]

        problem_fields.update(fields)

        if issue.startswith("District") and current["district_name"]:
            text = (
                f"District \u201c{current['district_name']}\u201d isn't "
                "recognised. Choose one from the list."
            )
            if original.get("village_name"):
                text += (
                    f" Village \u201c{original['village_name']}\u201d can't "
                    "be checked until you do."
                )
                problem_fields.add("village_name")
        elif len(fields) == 1 and issue.startswith(FIELD_LABELS[fields[0]]):
            field = fields[0]
            if current[field]:
                text = f"{issue} It says \u201c{current[field]}\u201d."

        problems.append(text)

    changed_fields = set()
    reformatted_fields = set()

    for adjustment in row["adjustments"]:

        field = adjustment["field"]
        before = original.get(field)
        after = current[field]

        # Nothing useful to say about a district that is still wrong.
        if field in problem_fields:
            continue

        # A tidied date layout is covered by the note above the table.
        if field == "visit_date" and read_day_first(before, after):
            reformatted_fields.add(field)
            continue

        changed_fields.add(field)

        if field == "village_name" and after == "Unknown village":
            if before:
                text = (
                    f"Village \u201c{before}\u201d not found in "
                    f"{district_name or 'this district'}, so set to "
                    "Unknown village."
                )
                if row["suggestions"]:
                    text += f" Did you mean {' or '.join(row['suggestions'])}?"
            else:
                text = "Village was blank, so set to Unknown village."
        elif not before:
            text = f"{short[field]} was blank, now {after}."
        elif not after:
            text = f"{short[field]} \u201c{before}\u201d removed."
        else:
            text = f"{short[field]}: \u201c{before}\u201d changed to {after}."
            if field == "visit_date" and parse_date(before) == after:
                text = text[:-1] + " (read as month/day/year)."

        fixes.append(text)

    if row["status"] == "VILLAGE" and "village_name" not in changed_fields:
        changed_fields.add("village_name")
        fixes.append(
            "Village is unknown. It can be matched later on Data Quality."
        )

    row["problems"] = problems
    row["fixes"] = fixes
    row["problem_fields"] = sorted(problem_fields)
    row["changed_fields"] = sorted(changed_fields)
    row["reformatted_fields"] = sorted(reformatted_fields)


def _build_household_review(
    conn,
    file_content,
    selected_mappings,
    submitted_corrections=None
):

    headers, records = read_csv_content(file_content)

    corrections = load_corrections(conn)
    submitted_corrections = submitted_corrections or {}

    # Convert form fields such as row_2_district_name
    # into row-number and standard-field corrections.
    row_edits = {}

    for key, value in submitted_corrections.items():

        if not key.startswith("row_"):
            continue

        parts = key.split("_", 2)

        if len(parts) != 3:
            continue

        try:
            row_number = int(parts[1])
        except ValueError:
            continue

        field = parts[2]

        if field not in STANDARD_FIELDS:
            continue

        row_edits.setdefault(row_number, {})[field] = value

    rows = []
    import_details = []

    seen_refs = set()
    seen_names = set()

    for row_number, original_row in enumerate(
        records,
        start=2
    ):

        household = map_incoming_fields(
            original_row,
            selected_mappings
        )

        # Preserve the mapped incoming values for display.
        original_values = household.copy()

        # Apply any administrator edits from the review grid.
        for field, value in row_edits.get(
            row_number,
            {}
        ).items():

            household[field] = value

        validation = validate_household(
            conn,
            household,
            corrections
        )

        # Keep showing what changed from the file after a re-check.
        listed = {a["field"] for a in validation["adjustments"]}

        for field, value in household.items():

            before = clean_text(original_values.get(field))

            if field not in listed and (before or "") != (value or ""):
                validation["adjustments"].append({
                    "field": field,
                    "label": FIELD_LABELS[field],
                    "original": before,
                    "corrected": value,
                    "reason": "Changed from file"
                })
                validation["was_corrected"] = True

        # Report each change against the value in the file.
        for adjustment in validation["adjustments"]:
            adjustment["original"] = clean_text(
                original_values.get(adjustment["field"])
            )

        issues = list(validation["issues"])

        village = validation["village"]

        # Check for duplicates within this uploaded file.
        if village:


            village_key = (
                village["village_id"]
                if village["village_id"] is not None
                else (
                    validation["district"]["district_id"],
                    "Unknown village"
                )
            )

            household_ref = clean_text(
                household["household_ref"]
            )

            if household_ref:
                ref_key = household_ref.casefold()

                if ref_key in seen_refs:
                    issues.append(
                        "Household reference is duplicated "
                        "within this uploaded file."
                    )
                else:
                    seen_refs.add(ref_key)

            name_key = (
                village_key,
                normalise_match(
                    household["household_head_name"]
                )
            )

            if name_key[1]:

                if name_key in seen_names:
                    issues.append(
                        "Possible duplicate: the same household "
                        "head name appears more than once in "
                        "this uploaded file for the same village."
                    )
                else:
                    seen_names.add(name_key)

        # Red first, then unknown villages, then other changes.
        # A date that only changed layout does not count as a change.
        other_changes = [
            a for a in validation["adjustments"]
            if not (
                a["field"] == "visit_date"
                and read_day_first(a["original"], a["corrected"])
            )
        ]

        if issues:
            status = "RED"
        elif household["village_name"] == "Unknown village":
            status = "VILLAGE"
        elif other_changes:
            status = "YELLOW"
        else:
            status = "GREEN"

        suggestions = []
        village_unmatched = False
        show_hint = False
        original_village = original_values.get("village_name")
        district_row = validation["district"]

        if clean_text(original_village) and district_row:

            direct, _ = resolve_village(
                conn, original_village, district_row["district_id"]
            )

            if not direct:
                village_unmatched = True
                known, corrected = apply_correction(
                    original_village, "village", corrections
                )

                # No need to suggest if the correction table has it
                if not (corrected and resolve_village(
                    conn, known, district_row["district_id"]
                )[0]):
                    show_hint = True
                    suggestions = suggest_villages(
                        conn, original_village, district_row["district_id"]
                    )

        row = {
            "village_unmatched": village_unmatched,
            "show_hint": show_hint,
            "suggestions": suggestions,
            "row_number": row_number,
            "status": status,
            "issues": issues,
            "adjustments": validation["adjustments"],
            "original_values": original_values,
            "values": household.copy(),
            "district_id": (
                validation["district"]["district_id"]
                if validation["district"]
                else None
            ),
            "village_id": (
                validation["village"]["village_id"]
                if validation["village"]
                else None
            ),
        }

        describe_row(
            row,
            district_row["district_name"] if district_row else None
        )

        rows.append(row)

        import_details.append({
            "row_number": row_number,
            "original_row": original_row,
            "household": household,
            "validation": validation,
            "issues": issues,
            "status": status,
        })

    # Keep the required display order.
    ordered_rows = (
        [row for row in rows if row["status"] == "RED"]
        + [row for row in rows if row["status"] == "VILLAGE"]
        + [row for row in rows if row["status"] == "YELLOW"]
        + [row for row in rows if row["status"] == "GREEN"]
    )

    districts = [
        dict(row)
        for row in conn.execute("""
            SELECT district_id, district_name
            FROM district
            ORDER BY district_name
        """).fetchall()
    ]

    villages = [
        dict(row)
        for row in conn.execute("""
            SELECT village_id, village_name, district_id
            FROM village
            ORDER BY village_name
        """).fetchall()
    ]

    review = {
        "rows": ordered_rows,
        "red_rows": [
            row for row in ordered_rows
            if row["status"] == "RED"
        ],
        "yellow_rows": [
            row for row in ordered_rows
            if row["status"] == "YELLOW"
        ],
        "green_rows": [
            row for row in ordered_rows
            if row["status"] == "GREEN"
        ],
        "red_count": sum(
            1 for row in rows
            if row["status"] == "RED"
        ),
        "village_count": sum(
            1 for row in rows
            if row["status"] == "VILLAGE"
        ),
        "date_count": sum(
            1 for row in rows
            if "visit_date" in row["reformatted_fields"]
        ),
        "yellow_count": sum(
            1 for row in rows
            if row["status"] == "YELLOW"
        ),
        "green_count": sum(
            1 for row in rows
            if row["status"] == "GREEN"
        ),
        "record_count": len(rows),
        "districts": districts,
        "villages": villages,
        "headers": headers,
        "can_import": not any(
            row["status"] == "RED"
            for row in rows
        ),
    }

    return review, import_details



# Prepare review without importing records


def prepare_household_review(
    file_content,
    selected_mappings,
    submitted_corrections=None
):

    if isinstance(file_content, str):
        file_content = file_content.encode("utf-8-sig")

    conn = get_db_connection()

    try:
        prepare_database(conn)

        preview = preview_household_csv(
            file_content,
            conn,
            selected_mappings
        )

        if not preview["ready"]:
            raise ValueError(
                " ".join(preview["issues"])
            )

        review, _ = _build_household_review(
            conn,
            file_content,
            selected_mappings,
            submitted_corrections
        )

        return review

    finally:
        conn.close()



# Create or retrieve Unknown village village


def get_or_create_unclassified_village(
    conn,
    district_id
):

    village = conn.execute("""
        SELECT village_id, village_name
        FROM village
        WHERE district_id = ?
          AND village_name = 'Unknown village'
    """, (district_id,)).fetchone()

    if village:
        return village["village_id"]

    conn.execute("""
        INSERT OR IGNORE INTO village (
            village_name,
            district_id
        )
        VALUES ('Unknown village', ?)
    """, (district_id,))

    village = conn.execute("""
        SELECT village_id
        FROM village
        WHERE district_id = ?
          AND village_name = 'Unknown village'
    """, (district_id,)).fetchone()

    if not village:
        raise ValueError(
            "Could not create or retrieve the Unknown village "
            "village reference for this district."
        )

    return village["village_id"]



# Execute the reviewed household import


def execute_household_review(
    file_content,
    filename,
    selected_mappings,
    submitted_corrections=None
):

    if isinstance(file_content, str):
        file_content = file_content.encode("utf-8-sig")

    file_hash = calculate_file_hash(file_content)

    conn = get_db_connection()

    try:

        prepare_database(conn)

        # Prevent the same file being imported twice.
        existing_batch = conn.execute("""
            SELECT batch_id
            FROM import_batch
            WHERE file_hash = ?
        """, (file_hash,)).fetchone()

        if existing_batch:
            raise ValueError(
                "This exact file has already been imported. "
                f"Existing batch ID: {existing_batch['batch_id']}"
            )

        preview = preview_household_csv(
            file_content,
            conn,
            selected_mappings
        )

        if not preview["ready"]:
            raise ValueError(
                " ".join(preview["issues"])
            )

        # Rebuild and validate the review on the server.
        # Never rely on the browser's displayed status.
        review, import_details = _build_household_review(
            conn,
            file_content,
            selected_mappings,
            submitted_corrections
        )

        if not review["can_import"]:

            raise ValueError(
                f"{review['red_count']} record(s) still need "
                "correction before the batch can be imported."
            )

        conn.execute("BEGIN")

        save_field_mappings(
            conn,
            selected_mappings
        )

        import_reference = (
            "IMP-" + uuid.uuid4().hex[:12].upper()
        )

        cursor = conn.execute("""
            INSERT INTO import_batch (
                partner_code,
                filename,
                record_type,
                file_hash,
                batch_status,
                import_reference,
                import_code
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (
            "CSVIMPORT_HH",
            filename,
            "HOUSEHOLD",
            file_hash,
            "PROCESSING",
            import_reference,
            "CSVIMPORT_HH",
        ))

        batch_id = cursor.lastrowid

        # Don't learn from practice runs, so the sample stays messy.
        if not filename.startswith(SAMPLE_PREFIX):
            save_village_corrections(conn, review["rows"])

        imported_count = 0
        corrected_count = 0

        for detail in import_details:

            original_row = detail["original_row"]
            household = detail["household"]
            validation = detail["validation"]

            # Preserve the untouched original CSV row.
            raw_json = json.dumps(
                original_row,
                ensure_ascii=False
            )

            cursor = conn.execute("""
                INSERT INTO raw_incoming_record (
                    batch_id,
                    row_number,
                    raw_data
                )
                VALUES (?, ?, ?)
            """, (
                batch_id,
                detail["row_number"],
                raw_json
            ))

            raw_record_id = cursor.lastrowid

            # An unmatched village is assigned to the
            # Unknown village reference for its district.
            if (
                validation["village"]
                and validation["village"]["village_id"] is None
            ):

                village_id = get_or_create_unclassified_village(
                    conn,
                    validation["district"]["district_id"]
                )

                validation["village"]["village_id"] = village_id

            household_id = insert_household(
                conn,
                household,
                validation
            )

            conn.execute("""
                UPDATE household
                SET reported_village = ?, source_record_id = ?
                WHERE household_id = ?
            """, (
                clean_text(map_incoming_fields(
                    original_row, selected_mappings
                )["village_name"]),
                raw_record_id,
                household_id
            ))

            imported_count += 1

            if validation["was_corrected"]:
                corrected_count += 1

        conn.execute("""
            UPDATE import_batch
            SET batch_status = 'COMPLETED'
            WHERE batch_id = ?
        """, (batch_id,))

        conn.commit()

        return {
            "batch_id": batch_id,
            "import_reference": import_reference,
            "import_code": "CSVIMPORT_HH",
            "filename": filename,
            "imported_count": imported_count,
            "held_count": 0,
            "corrected_count": corrected_count,
            "file_hash": file_hash,
        }

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()


# Import household CSV


def import_households(
    file_content,
    filename,
    selected_mappings
):

    if isinstance(file_content, str):
        file_content = file_content.encode("utf-8-sig")

    file_hash = calculate_file_hash(file_content)

    headers, records = read_csv_content(file_content)

    conn = get_db_connection()

    try:

        prepare_database(conn)

        existing_batch = conn.execute("""
            SELECT batch_id
            FROM import_batch
            WHERE file_hash = ?
        """, (file_hash,)).fetchone()

        if existing_batch:
            raise ValueError(
                "This exact file has already been imported. "
                f"Existing batch ID: {existing_batch['batch_id']}"
            )

        preview = preview_household_csv(
            file_content,
            conn,
            selected_mappings
        )

        if not preview["ready"]:
            raise ValueError(
                " ".join(preview["issues"])
            )

        corrections = load_corrections(conn)

        conn.execute("BEGIN")

        save_field_mappings(
            conn,
            selected_mappings
        )

        import_reference = (
            "IMP-" + uuid.uuid4().hex[:12].upper()
        )

        cursor = conn.execute("""
            INSERT INTO import_batch (
                partner_code,
                filename,
                record_type,
                file_hash,
                batch_status,
                import_reference,
                import_code
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (
            "CSVIMPORT_HH",
            filename,
            "HOUSEHOLD",
            file_hash,
            "PROCESSING",
            import_reference,
            "CSVIMPORT_HH",
        ))

        batch_id = cursor.lastrowid

        imported_count = 0
        held_count = 0
        corrected_count = 0

        for row_number, original_row in enumerate(
            records,
            start=2
        ):

            household = map_incoming_fields(
                original_row,
                selected_mappings
            )

            # Always preserve the original incoming CSV row.
            raw_json = json.dumps(
                original_row,
                ensure_ascii=False
            )

            cursor = conn.execute("""
                INSERT INTO raw_incoming_record (
                    batch_id,
                    row_number,
                    raw_data
                )
                VALUES (?, ?, ?)
            """, (
                batch_id,
                row_number,
                raw_json
            ))

            raw_record_id = cursor.lastrowid

            validation = validate_household(
                conn,
                household,
                corrections
            )

            if validation["was_corrected"]:
                corrected_count += 1

            if validation["issues"]:

                save_staging_record(
                    conn,
                    raw_record_id,
                    household,
                    validation
                )

                held_count += 1

            else:

                insert_household(
                    conn,
                    household,
                    validation
                )

                imported_count += 1

        batch_status = (
            "COMPLETED_WITH_ERRORS"
            if held_count
            else "COMPLETED"
        )

        conn.execute("""
            UPDATE import_batch
            SET batch_status = ?
            WHERE batch_id = ?
        """, (
            batch_status,
            batch_id
        ))

        conn.commit()

        return {
            "batch_id": batch_id,
            "import_reference": import_reference,
            "import_code": "CSVIMPORT_HH",
            "filename": filename,
            "imported_count": imported_count,
            "held_count": held_count,
            "corrected_count": corrected_count,
            "file_hash": file_hash,
        }

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()



# Run importer directly for testing


if __name__ == "__main__":

    if not CSV_FILE.exists():
        raise FileNotFoundError(
            f"CSV file not found: {CSV_FILE}"
        )

    with open(CSV_FILE, "rb") as file:
        content = file.read()

    conn = get_db_connection()

    try:
        preview = preview_household_csv(
            content,
            conn
        )
    finally:
        conn.close()

    print("Suggested mappings:")

    for mapping in preview["mapping_fields"]:
        print(
            f"{mapping['label']}: "
            f"{mapping['incoming'] or 'Not mapped'}"
        )

    print()
    print("Preview ready:", preview["ready"])
