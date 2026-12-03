#Filling gaps: unmatched villages and missing head of household names

import json
from ingestion.import_households import (
    clean_text,
    district_villages,
    normalise_heading,
    parse_coordinate,
    suggest_villages,
)
from ingestion.location_check import in_malawi

UNKNOWN = "Unknown village"


def _original_row(conn, household):
    """The untouched CSV row a household came from, if there is one."""

    if household["source_record_id"]:
        found = conn.execute(
            "SELECT raw_data FROM raw_incoming_record WHERE raw_record_id = ?",
            (household["source_record_id"],)
        ).fetchone()
    else:
        # Imported before the link was stored: match on the reference.
        found = conn.execute("""
            SELECT raw_data FROM raw_incoming_record
            WHERE instr(raw_data, ?) > 0
            ORDER BY raw_record_id DESC
        """, (json.dumps(household["household_ref"]),)).fetchone()

    try:
        return json.loads(found["raw_data"]) if found else {}
    except ValueError:
        return {}


def _village_from_row(conn, row):

    headings = {
        normalise_heading(found["partner_field_name"])
        for found in conn.execute("""
            SELECT partner_field_name FROM field_mapping
            WHERE standard_field = 'village_name'
        """)
    }

    for heading, value in row.items():
        if normalise_heading(heading) in headings:
            return clean_text(value)

    return None


def _options(conn, district_id):
    """Village choices, grouped by district."""

    districts = conn.execute("""
        SELECT district_id, district_name FROM district
        WHERE ? IS NULL OR district_id = ?
        ORDER BY district_name
    """, (district_id, district_id)).fetchall()

    return [
        {
            "district_name": district["district_name"],
            "villages": sorted(
                (
                    dict(village)
                    for village in district_villages(
                        conn, district["district_id"]
                    )
                    if village["village_name"] != UNKNOWN
                ),
                key=lambda village: village["village_name"]
            ),
        }
        for district in districts
    ]


def _item(conn, item_id, reference, head, district_id,
          district_name, reported, original):

    suggestions = []

    if reported and district_id:
        suggestions = suggest_villages(conn, reported, district_id)

    return {
        "id": item_id,
        "reference": reference,
        "head": head,
        "district_id": district_id,
        "district_name": district_name,
        "reported": reported,
        "original": original,
        "suggestions": suggestions,
        "options": _options(conn, district_id),
    }


def items_to_review(conn):

    items = []

    # Imported, but waiting for a proper village.
    for household in conn.execute("""
        SELECT h.household_id, h.household_ref, h.household_head_name,
               h.reported_village, h.source_record_id,
               d.district_id, d.district_name
        FROM household h
        JOIN village v ON v.village_id = h.village_id
        JOIN district d ON d.district_id = v.district_id
        WHERE v.village_name = ?
        ORDER BY d.district_name, h.household_ref
    """, (UNKNOWN,)).fetchall():

        original = _original_row(conn, household)
        reported = (
            household["reported_village"]
            or _village_from_row(conn, original)
        )

        items.append(_item(
            conn, household["household_id"],
            household["household_ref"], household["household_head_name"],
            household["district_id"], household["district_name"],
            reported, original
        ))

    return items


def _chosen_village(conn, item, village_id, new_name):
    """The village picked from the list, or a newly added one."""

    new_name = clean_text(new_name)

    if new_name:

        if not item["district_id"]:
            raise ValueError("Pick from the list: the district isn't known.")

        if new_name.casefold() == UNKNOWN.casefold():
            raise ValueError("Please give the village's real name.")

        conn.execute("""
            INSERT OR IGNORE INTO village (village_name, district_id)
            VALUES (?, ?)
        """, (new_name, item["district_id"]))

        return conn.execute("""
            SELECT village_id, village_name FROM village
            WHERE district_id = ? AND village_name = ?
        """, (item["district_id"], new_name)).fetchone()

    allowed = {
        str(village["village_id"]): village
        for group in item["options"]
        for village in group["villages"]
    }

    if village_id not in allowed:
        raise ValueError("Choose a village, or type a new one.")

    return allowed[village_id]


def resolve_item(conn, item_id, village_id, new_name, remember):
    """Save the village. Returns a message saying what happened."""

    item = next(
        (
            found for found in items_to_review(conn)
            if found["id"] == item_id
        ),
        None
    )

    if not item:
        raise ValueError("That record has already been dealt with.")

    village = _chosen_village(conn, item, village_id, new_name)

    conn.execute("""
        UPDATE household
        SET village_id = ?, reported_village = ?
        WHERE household_id = ?
    """, (village["village_id"], item["reported"], item_id))

    message = f"{item['reference']} moved to {village['village_name']}."

    reported = item["reported"]

    if (
        remember
        and reported
        and reported.casefold() != village["village_name"].casefold()
    ):
        conn.execute("""
            INSERT INTO correction_lookup (
                field_type, incoming_value, correct_value, is_active
            )
            VALUES ('village', ?, ?, 1)
            ON CONFLICT(field_type, incoming_value)
            DO UPDATE SET
                correct_value = excluded.correct_value,
                is_active = 1
        """, (reported, village["village_name"]))

        message += (
            f" “{reported}” will be read as "
            f"{village['village_name']} next time."
        )

    conn.commit()

    return message


def households_without_head(conn):
    """Registered by GPS location alone, so the name is still needed."""

    return conn.execute("""
        SELECT h.household_id, h.household_ref, h.visit_date,
               h.fieldworker_code, h.latitude, h.longitude,
               v.village_name, d.district_name
        FROM household h
        JOIN village v ON v.village_id = h.village_id
        JOIN district d ON d.district_id = v.district_id
        WHERE trim(coalesce(h.household_head_name, '')) = ''
        ORDER BY d.district_name, h.household_ref
    """).fetchall()


def save_head_name(conn, household_id, name):

    name = clean_text(name)

    if not name:
        raise ValueError("Please type the head of household's name.")

    updated = conn.execute("""
        UPDATE household
        SET household_head_name = ?
        WHERE household_id = ?
          AND trim(coalesce(household_head_name, '')) = ''
    """, (name, household_id)).rowcount

    if not updated:
        raise ValueError("That record has already been dealt with.")

    conn.commit()

    return "Head of household name saved."


def households_outside_malawi(conn):
    """GPS locations that can't be right for this programme."""

    rows = conn.execute("""
        SELECT h.household_id, h.household_ref, h.household_head_name,
               h.visit_date, h.fieldworker_code, h.latitude, h.longitude,
               v.village_name, d.district_name
        FROM household h
        JOIN village v ON v.village_id = h.village_id
        JOIN district d ON d.district_id = v.district_id
        WHERE h.latitude IS NOT NULL AND h.longitude IS NOT NULL
        ORDER BY d.district_name, h.household_ref
    """).fetchall()

    return [
        row for row in rows
        if not in_malawi(row["latitude"], row["longitude"])
    ]


def save_location(conn, household_id, latitude, longitude):

    latitude = parse_coordinate(latitude)
    longitude = parse_coordinate(longitude)

    if latitude is None or longitude is None:
        raise ValueError("Please give both latitude and longitude as numbers.")

    if not in_malawi(latitude, longitude):
        raise ValueError(
            "That location is still outside Malawi. Latitude there is "
            "negative, for example -13.98, with longitude about 33.78."
        )

    updated = conn.execute("""
        UPDATE household
        SET latitude = ?, longitude = ?, location_accuracy = NULL
        WHERE household_id = ?
    """, (latitude, longitude, household_id)).rowcount

    if not updated:
        raise ValueError("That household could not be found.")

    conn.commit()

    return "Location saved."
