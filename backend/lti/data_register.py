# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Universität Osnabrück (virtUOS)

"""Personal-data register entries of the LTI course pools."""

from common.data_register import Entry


def _lti_used() -> bool:
    from basicbar_lti.models import LtiPlatform

    from catalog.models import ResourcePool

    # Personal pools outlive a deleted platform registration.
    return (
        LtiPlatform.objects.exists()
        or ResourcePool.objects.filter(owner__isnull=False).exists()
    )


ENTRIES = [
    Entry(
        key="lti.course_pools",
        category="Kurs-Pools über Lernplattformen",
        data="Beim Aufruf aus einer Lernplattform (LTI) übermittelt diese "
        "Angaben zur Person und zum Kurs, u. a. Name, E-Mail-Adresse, eine "
        "plattforminterne Nutzerkennung, Rollen im Kurs und Kursangaben "
        "(Kennung und Titel) sowie ggf. weitere Kennungen der Plattform wie "
        "Benutzername oder Personenkennung. Bei Konten, die über die "
        "Lernplattform angelegt wurden, werden alle mit dem Aufruf "
        "übermittelten Angaben am Konto gespeichert und bei jedem Aufruf "
        "aktualisiert. Gespeichert werden außerdem die Verknüpfung der "
        "Nutzerkennung der Lernplattform mit dem Konto, die Mitgliedschaft "
        "in der Gruppe eines Kurses, die Verknüpfung eines Kurses mit einem "
        "Pool (Kurskennung, Kurstitel, anlegende Lehrperson) und bei "
        "persönlichen Pools die Lehrperson, der der Pool gehört.",
        purpose="Zugang der Kursteilnehmenden zu den Gegenständen eines "
        "Kurses ohne gesonderte Anmeldung, Verwaltung persönlicher Pools "
        "durch Lehrende.",
        legal_basis="Art. 6 Abs. 1 lit. e DSGVO.",
        retention="Die Verknüpfung mit der Lernplattform und die "
        "Kursgruppen-Mitgliedschaften werden bei der Anonymisierung des "
        "Kontos entfernt, die Kursgruppe mit der Kursverknüpfung gelöscht. "
        "Kursverknüpfungen bleiben bis zu ihrer Löschung, die Zuordnung "
        "persönlicher Pools bis zur Löschung des Pools oder des Kontos.",
        fields=(
            "basicbar_lti.LtiUserLink.user",
            "basicbar_lti.LtiUserLink.sub",
            "basicbar_lti.LtiUserLink.platform",
            "basicbar_lti.LtiUserLink.created_at",
            "lti.LtiCourseLink.context_id",
            "lti.LtiCourseLink.title",
            "lti.LtiCourseLink.pool",
            "lti.LtiCourseLink.created_by",
            "catalog.ResourcePool.owner",
        ),
        active=_lti_used,
    ),
]
