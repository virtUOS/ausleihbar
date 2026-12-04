# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Universität Osnabrück (virtUOS)

"""Personal-data register entries of the LTI course pools."""

from common.data_register import Entry


def _lti_used() -> bool:
    from basicbar_lti.models import LtiPlatform, LtiUserLink
    from django.contrib.auth import get_user_model

    from accounts.eligibility import LTI_SUBJECT_PREFIX
    from catalog.models import ResourcePool

    from .models import LtiCourseLink

    # Stored data outlives a deleted platform registration: LMS accounts,
    # user links, course links and personal pools (trashed ones too —
    # they keep their owner until purged).
    return (
        LtiPlatform.objects.exists()
        or LtiUserLink.objects.exists()
        or LtiCourseLink.objects.exists()
        or get_user_model().objects.filter(
            subject__startswith=LTI_SUBJECT_PREFIX
        ).exists()
        or ResourcePool.all_objects.filter(owner__isnull=False).exists()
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
        "persönlichen Pools die Lehrperson, der der Pool gehört. Kurzzeitig "
        "im Zwischenspeicher des Servers liegen die übermittelten Angaben "
        "eines Aufrufs (bis zu 5 Minuten) und, wenn die Anwendung aus der "
        "Lernplattform in einem neuen Tab geöffnet wird, eine einmalige "
        "Übergabe mit Konto-Kennung, Zielseite und Kurs (bis zu 2 Minuten).",
        purpose="Zugang der Kursteilnehmenden zu den Gegenständen eines "
        "Kurses ohne gesonderte Anmeldung, Verwaltung persönlicher Pools "
        "durch Lehrende.",
        legal_basis="Art. 6 Abs. 1 lit. e DSGVO.",
        retention="Die Verknüpfung mit der Lernplattform und die "
        "Kursgruppen-Mitgliedschaften werden bei der Anonymisierung des "
        "Kontos entfernt, die Kursgruppe mit der Kursverknüpfung gelöscht. "
        "Kursverknüpfungen bleiben bis zu ihrer Löschung, die Zuordnung "
        "persönlicher Pools bis zur Löschung des Pools oder des Kontos. "
        "Die Einträge im Zwischenspeicher verfallen nach ihrer Frist (die "
        "Übergabe auch mit ihrer Verwendung) und werden bei der "
        "regelmäßigen Bereinigung des Zwischenspeichers gelöscht.",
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
