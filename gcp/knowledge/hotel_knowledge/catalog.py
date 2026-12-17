"""Official property roster shared by the knowledge wrapper and the ADK agent."""

from __future__ import annotations

import re

SHARED_PROPERTY_ID = "chain-wide"
PROPERTY_ID_PATTERN = re.compile(r"^HTL-0(0[1-9]|1[0-9]|20)$")

PROPERTY_NAMES: dict[str, str] = {
    "HTL-001": "Hotel Seattle Waterfront",
    "HTL-002": "Hotel Vancouver Coal Harbour",
    "HTL-003": "Hotel San Francisco Embarcadero",
    "HTL-004": "Hotel Scottsdale Sonoran Resort",
    "HTL-005": "Hotel Chicago River North",
    "HTL-006": "Hotel New York Midtown",
    "HTL-007": "Hotel Miami South Beach",
    "HTL-008": "Hotel Mexico City Polanco",
    "HTL-009": "Hotel London Mayfair",
    "HTL-010": "Hotel Paris Left Bank",
    "HTL-011": "Hotel Amsterdam Canal Quarter",
    "HTL-012": "Hotel Lisbon Baixa",
    "HTL-013": "Hotel Barcelona Eixample",
    "HTL-014": "Hotel Rome Via Veneto",
    "HTL-015": "Hotel Vienna Ring",
    "HTL-016": "Hotel Buenos Aires Puerto Madero",
    "HTL-017": "Hotel Rio Copacabana",
    "HTL-018": "Hotel Sao Paulo Jardins",
    "HTL-019": "Hotel Lima Miraflores",
    "HTL-020": "Hotel Cartagena Walled City",
}


def is_property_id(value: str) -> bool:
    return bool(PROPERTY_ID_PATTERN.match(value))


def official_property_name(property_id: str) -> str:
    return PROPERTY_NAMES[property_id]


def named_property_ids(text: str) -> list[str]:
    """Property IDs whose official name (without the 'Hotel ' prefix) appears in text."""
    normalized = text.casefold()
    return [
        key
        for key, name in PROPERTY_NAMES.items()
        if name.removeprefix("Hotel ").casefold() in normalized
    ]
