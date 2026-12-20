"""Реестр видов документов.

Вид без собственного разбора файла добавляется записью в settings.DOCUMENT_TYPES.
Ключи naming_strategy и metadata_extractor ссылаются на классы, которые живут в коде.
Слоты компаньонов и профиль жизненного цикла — поля спецификации вида.
"""

from __future__ import annotations

from dataclasses import dataclass

from django.conf import settings
from django.core.exceptions import ValidationError


class UnknownDocumentType(LookupError):
    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


class DocumentTypeConfigError(LookupError):
    def __init__(self, code: str, key: str) -> None:
        self.code = code
        self.key = key
        super().__init__(f'{code}: {key}')


@dataclass(frozen=True)
class CompanionSlot:
    code: str
    anchor: str  # 'document' | 'edition'
    cardinality: str  # '0..1' | '0..n' | '1'
    generator: str | None = None
    delete_with_parent: bool = True


@dataclass(frozen=True)
class DocumentTypeSpec:
    code: str
    label: str
    file_extensions: tuple[str, ...]
    naming_strategy: str
    metadata_extractor: str | None = None
    companions: tuple[CompanionSlot, ...] = ()
    lifecycle: object | None = None  # LifecycleProfile | None; избегаем цикличного импорта в аннотации
    label_plural: str = ''


PRINTED_FORM_LIFECYCLE = {
    'statuses': [
        {'code': 'new', 'label': 'Черновик'},
        {'code': 'approved', 'label': 'Утверждён'},
        {'code': 'trashed', 'label': 'В корзине'},
    ],
    'transitions': [
        {
            'action': 'approve',
            'label': 'Утвердить',
            'from': 'new',
            'to': 'approved',
            'roles': ['reviewer', 'administrator'],
        },
    ],
    'create_roles': ['reviewer', 'administrator'],
    'update_roles': ['reviewer', 'administrator'],
    'view_roles': [
        'reader',
        'curriculum_developer',
        'reviewer',
        'manager',
        'administrator',
    ],
}


DEFAULT_DOCUMENT_TYPES: tuple[dict, ...] = (
    {
        'code': 'plx',
        'label': 'Учебный план (PLX)',
        'label_plural': 'Учебные планы',
        'file_extensions': ('.plx',),
        'naming_strategy': 'plx',
        'metadata_extractor': 'plx',
        'companions': (
            {
                'code': 'printed_form',
                'anchor': 'edition',
                'cardinality': '0..1',
                'generator': None,
            },
        ),
    },
    {
        'code': 'printed_form',
        'label': 'Печатная форма',
        'label_plural': 'Печатные формы',
        'file_extensions': ('.pdf', '.xlsx'),
        'naming_strategy': 'filename',
        'metadata_extractor': None,
        'lifecycle': PRINTED_FORM_LIFECYCLE,
    },
    {
        'code': 'generic',
        'label': 'Общий документ',
        'label_plural': 'Общие документы',
        'file_extensions': (),
        'naming_strategy': 'filename',
        'metadata_extractor': None,
    },
)


def _parse_companions(raw) -> tuple[CompanionSlot, ...]:
    slots: list[CompanionSlot] = []
    for item in raw or ():
        slots.append(
            CompanionSlot(
                code=str(item['code']),
                anchor=str(item.get('anchor') or 'document'),
                cardinality=str(item.get('cardinality') or '0..n'),
                generator=(str(item['generator']) if item.get('generator') else None),
                delete_with_parent=bool(item.get('delete_with_parent', True)),
            )
        )
    return tuple(slots)


def _parse_lifecycle(raw):
    if not raw:
        return None
    from documents.lifecycle import _parse_lifecycle as parse

    return parse(raw)


def _raw_config() -> list[dict]:
    configured = getattr(settings, 'DOCUMENT_TYPES', None)
    if not configured:
        return [dict(item) for item in DEFAULT_DOCUMENT_TYPES]
    return list(configured)


def _specs_from_settings() -> list[DocumentTypeSpec]:
    specs: list[DocumentTypeSpec] = []
    for item in _raw_config():
        extractor = item.get('metadata_extractor') or None
        label = str(item['label'])
        plural = str(item.get('label_plural') or '').strip() or label
        specs.append(
            DocumentTypeSpec(
                code=str(item['code']),
                label=label,
                label_plural=plural,
                file_extensions=tuple(item.get('file_extensions') or ()),
                naming_strategy=str(item.get('naming_strategy') or 'filename'),
                metadata_extractor=str(extractor) if extractor else None,
                companions=_parse_companions(item.get('companions')),
                lifecycle=_parse_lifecycle(item.get('lifecycle')),
            )
        )
    return specs


def _specs_from_db() -> list[DocumentTypeSpec] | None:
    """Записи видов в базе. None — таблицы ещё нет или она пуста."""
    from django.db.utils import OperationalError, ProgrammingError

    try:
        from documents.lifecycle import profile_from_record
        from documents.models import DocumentKind, DocumentLifecycleProfile
    except Exception:  # noqa: BLE001 - приложения ещё не готовы
        return None

    try:
        kinds = list(DocumentKind.objects.prefetch_related('slots').order_by('position', 'code'))
    except (OperationalError, ProgrammingError):
        return None
    if not kinds:
        return None

    profiles = {
        row.document_type: row
        for row in DocumentLifecycleProfile.objects.prefetch_related('statuses', 'transitions')
    }
    specs: list[DocumentTypeSpec] = []
    for kind in kinds:
        profile = profiles.get(kind.code)
        lifecycle = profile_from_record(profile) if profile is not None else None
        extractor = (kind.metadata_extractor or '').strip() or None
        label = kind.label
        plural = (kind.label_plural or '').strip() or label
        specs.append(
            DocumentTypeSpec(
                code=kind.code,
                label=label,
                label_plural=plural,
                file_extensions=tuple(kind.file_extensions or ()),
                naming_strategy=kind.naming_strategy or 'filename',
                metadata_extractor=extractor,
                companions=tuple(
                    CompanionSlot(
                        code=slot.code,
                        anchor=slot.anchor or 'document',
                        cardinality=slot.cardinality or '0..n',
                        generator=slot.generator or None,
                        delete_with_parent=bool(slot.delete_with_parent),
                    )
                    for slot in kind.slots.all()
                ),
                lifecycle=lifecycle,
            )
        )
    return specs


def list_specs() -> list[DocumentTypeSpec]:
    stored = _specs_from_db()
    if stored is not None:
        return stored
    return _specs_from_settings()


def get_spec(code: str) -> DocumentTypeSpec:
    key = type_code(code)
    for spec in list_specs():
        if spec.code == key:
            return spec
    raise UnknownDocumentType(key)


def is_known(code: str) -> bool:
    key = type_code(code)
    return any(spec.code == key for spec in list_specs())


def label_for(code: str) -> str:
    try:
        return get_spec(code).label
    except UnknownDocumentType:
        return type_code(code)


def label_plural_for(code: str) -> str:
    try:
        spec = get_spec(code)
        return spec.label_plural or spec.label
    except UnknownDocumentType:
        return type_code(code)


def type_code(document_type: object) -> str:
    return str(document_type)


def companion_slots_for(document_type: str) -> tuple[CompanionSlot, ...]:
    try:
        return get_spec(document_type).companions
    except UnknownDocumentType:
        return ()


def slot_for(document_type: str, companion_code: str) -> CompanionSlot | None:
    for slot in companion_slots_for(document_type):
        if slot.code == companion_code:
            return slot
    return None


def validate_document_type(value: str) -> None:
    if not is_known(value):
        raise ValidationError(
            'Неизвестный вид документа: %(code)s',
            params={'code': value},
        )


def build_naming_strategy(code: str):
    from documents.strategies import GenericNamingStrategy, PlxNamingStrategy

    spec = get_spec(code)
    classes = {
        'plx': PlxNamingStrategy,
        'filename': GenericNamingStrategy,
    }
    cls = classes.get(spec.naming_strategy)
    if cls is None:
        raise DocumentTypeConfigError(spec.code, spec.naming_strategy)
    return cls()


def build_metadata_extractor(code: str):
    spec = get_spec(code)
    if not spec.metadata_extractor:
        return None
    from documents.infra.extractors import PlxMetadataExtractor

    classes = {
        'plx': PlxMetadataExtractor,
    }
    cls = classes.get(spec.metadata_extractor)
    if cls is None:
        raise DocumentTypeConfigError(spec.code, spec.metadata_extractor)
    return cls()
