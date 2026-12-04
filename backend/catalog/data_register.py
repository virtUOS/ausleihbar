# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Universität Osnabrück (virtUOS)

"""Personal-data register entries of the catalog app."""

from common.data_register import Entry

ENTRIES = [
    Entry(
        key="catalog.favorites",
        category="Merkliste",
        data="Von angemeldeten Personen als Favorit markierte Produkte.",
        purpose="Schnelles Wiederfinden und gemeinsame Verfügbarkeitsprüfung "
        "der markierten Produkte.",
        legal_basis="Art. 6 Abs. 1 lit. e DSGVO.",
        retention="Bis die Person den Favoriten entfernt bzw. bis zur "
        "Löschung des Kontos.",
        fields=(
            "catalog.Favorite.user",
            "catalog.Favorite.product",
        ),
    ),
]
