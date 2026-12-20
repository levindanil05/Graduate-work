import uuid

from django.db import models

from documents.document_types import label_for, validate_document_type


def _user_label(user_id: int | None) -> str:
    if not user_id:
        return ''
    from django.contrib.auth import get_user_model

    user = get_user_model().objects.filter(pk=user_id).first()
    if user is None:
        return ''
    return user.get_full_name() or user.username


class TimestampedModel(models.Model):
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Создан')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='Обновлён')

    class Meta:
        abstract = True


class VersionStatus(models.TextChoices):
    NEW = 'new', 'Новый (черновик)'
    ON_REVIEW = 'on_review', 'На проверке'
    NEEDS_FIX = 'needs_fix', 'Требует доработки'
    AGREED = 'agreed', 'Согласован УО'
    APPROVED = 'approved', 'Утверждён'
    ARCHIVED = 'archived', 'В архиве'
    INVALID = 'invalid', 'Некорректный'
    TRASHED = 'trashed', 'В корзине'


class DocumentType(models.TextChoices):
    PLX = 'plx', 'Учебный план (PLX)'
    GENERIC = 'generic', 'Общий документ'


class Document(TimestampedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    document_type = models.CharField(
        max_length=80,
        db_index=True,
        validators=[validate_document_type],
        verbose_name='Тип',
    )
    canonical_name = models.CharField(max_length=255, db_index=True, verbose_name='Каноническое имя')
    explanation = models.TextField(blank=True, default='', verbose_name='Пояснение')
    extra_data = models.JSONField(default=dict, blank=True, verbose_name='Доп. данные')
    current_version = models.ForeignKey(
        'DocumentVersion',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='+',
        verbose_name='Текущая редакция',
    )
    approved_version = models.ForeignKey(
        'DocumentVersion',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='+',
        verbose_name='Утверждённая редакция',
    )

    class Meta:
        verbose_name = 'Документ'
        verbose_name_plural = 'Документы'

    def __str__(self) -> str:
        return self.canonical_name

    def get_document_type_display(self) -> str:
        return label_for(self.document_type)


class DocumentAlias(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    document = models.ForeignKey(Document, on_delete=models.CASCADE, related_name='aliases')
    alias = models.CharField(max_length=255, db_index=True, unique=True, verbose_name='Синоним')
    alias_source = models.CharField(max_length=64, blank=True, default='', verbose_name='Источник синонима')

    class Meta:
        verbose_name = 'Синоним'
        verbose_name_plural = 'Синонимы'

    def __str__(self) -> str:
        return self.alias


class DocumentVersion(TimestampedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    document = models.ForeignKey(Document, on_delete=models.CASCADE, related_name='versions')
    # Код статуса — строка без закрытого списка: профиль вида задаёт допустимые коды.
    status = models.CharField(
        max_length=32,
        default=VersionStatus.NEW,
        db_index=True,
        verbose_name='Статус',
    )
    version_number = models.PositiveIntegerField(verbose_name='Номер редакции')
    source_filename = models.CharField(max_length=255, verbose_name='Имя файла')
    storage_key = models.CharField(max_length=500, verbose_name='Ключ хранения')
    content_hash = models.CharField(max_length=128, db_index=True, verbose_name='Хэш содержимого')
    created_by_user_id = models.IntegerField(null=True, blank=True, verbose_name='Автор')
    created_by_employee = models.ForeignKey(
        'employees.Employee',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='uploaded_versions',
        verbose_name='Кто загрузил',
    )
    original_filename = models.CharField(
        max_length=255, blank=True, default='', verbose_name='Исходное имя файла'
    )
    change_comment = models.TextField(blank=True, default='', verbose_name='Комментарий к редакции')
    extracted_metadata = models.JSONField(default=dict, blank=True, verbose_name='Реквизиты')
    error_messages = models.JSONField(default=list, blank=True, verbose_name='Ошибки')

    class Meta:
        verbose_name = 'Редакция документа'
        verbose_name_plural = 'Редакции документов'
        constraints = [
            models.UniqueConstraint(
                fields=['document', 'version_number'],
                name='uniq_document_version_number',
            )
        ]

    def __str__(self) -> str:
        return f'{self.document.canonical_name} v{self.version_number}'

    def get_status_display(self) -> str:
        from documents.lifecycle import status_label_for_type

        doc_type = getattr(self.document, 'document_type', None) if self.document_id else None
        return status_label_for_type(self.status, doc_type)

    @property
    def uploader_name(self) -> str:
        if self.created_by_employee_id:
            return self.created_by_employee.full_name
        return _user_label(self.created_by_user_id) or '—'

    @property
    def uploader_account_label(self) -> str:
        if self.created_by_employee_id:
            return self.created_by_employee.account_label
        return ''

    def meta_get(self, key: str, default=''):
        return self.extracted_metadata.get(key, default) if self.extracted_metadata else default

    @property
    def direction_code(self) -> str:
        return self.meta_get('direction_code')

    @property
    def direction(self) -> str:
        return self.meta_get('direction')

    @property
    def faculty(self) -> str:
        # В UI — русская аббр., иначе полное имя (не латиница).
        return self.meta_get('faculty_abbr_ru') or self.meta_get('faculty')

    @property
    def department(self) -> str:
        return self.meta_get('department_abbr_ru') or self.meta_get('department')

    @property
    def faculty_full(self) -> str:
        return self.meta_get('faculty')

    @property
    def department_full(self) -> str:
        return self.meta_get('department')

    @property
    def year_start(self):
        return self.extracted_metadata.get('year_start') if self.extracted_metadata else None

    @property
    def qualification(self) -> str:
        return self.meta_get('qualification')

    @property
    def profile(self) -> str:
        return self.meta_get('profile')

    @property
    def profiles(self) -> list:
        if not self.extracted_metadata:
            return []
        return list(self.extracted_metadata.get('profiles') or [])


class DiscussionThread(TimestampedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    document = models.OneToOneField(
        Document,
        on_delete=models.CASCADE,
        related_name='discussion_thread',
        verbose_name='Документ',
    )
    document_version = models.ForeignKey(
        DocumentVersion,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='discussion_threads',
        verbose_name='Редакция',
    )

    class Meta:
        verbose_name = 'Обсуждение'
        verbose_name_plural = 'Обсуждения'


class DiscussionMessage(TimestampedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    thread = models.ForeignKey(
        DiscussionThread,
        on_delete=models.CASCADE,
        related_name='messages',
        verbose_name='Тред',
    )
    author_id = models.IntegerField(null=True, blank=True, verbose_name='Автор')
    author_employee = models.ForeignKey(
        'employees.Employee',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='discussion_messages',
        verbose_name='Автор (сотрудник)',
    )
    after_message_id = models.UUIDField(null=True, blank=True)
    replies_to_message_id = models.UUIDField(null=True, blank=True)
    message = models.TextField(verbose_name='Сообщение')
    about_version = models.ForeignKey(
        DocumentVersion,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='discussion_messages',
        verbose_name='Редакция',
    )
    is_system = models.BooleanField(default=False, verbose_name='Служебное')

    @property
    def author_name(self) -> str:
        if self.author_employee_id:
            return self.author_employee.full_name
        return _user_label(self.author_id) or '—'

    @property
    def author_account_label(self) -> str:
        if self.author_employee_id:
            return self.author_employee.account_label
        return ''

    class Meta:
        verbose_name = 'Сообщение обсуждения'
        verbose_name_plural = 'Сообщения обсуждения'


class WorkflowTransition(TimestampedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    document_version = models.ForeignKey(
        DocumentVersion,
        on_delete=models.CASCADE,
        related_name='workflow_transitions',
        verbose_name='Редакция',
    )
    from_status = models.CharField(max_length=32, verbose_name='Из статуса')
    to_status = models.CharField(max_length=32, verbose_name='В статус')
    action = models.CharField(max_length=64, verbose_name='Действие')
    action_comment = models.TextField(blank=True, default='', verbose_name='Комментарий')
    actor_id = models.IntegerField(null=True, blank=True, verbose_name='Исполнитель')
    actor_employee = models.ForeignKey(
        'employees.Employee',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='workflow_transitions',
        verbose_name='Исполнитель (сотрудник)',
    )

    @property
    def actor_name(self) -> str:
        if self.actor_employee_id:
            return self.actor_employee.full_name
        return _user_label(self.actor_id) or '—'

    @property
    def actor_account_label(self) -> str:
        if self.actor_employee_id:
            return self.actor_employee.account_label
        return ''

    class Meta:
        verbose_name = 'Переход workflow'
        verbose_name_plural = 'Переходы workflow'


class DocumentLifecycleProfile(models.Model):
    document_type = models.CharField(max_length=80, unique=True, verbose_name='Вид документа')
    view_roles = models.JSONField(default=list, blank=True, verbose_name='Кто просматривает')
    create_roles = models.JSONField(default=list, blank=True, verbose_name='Кто создаёт')
    update_roles = models.JSONField(default=list, blank=True, verbose_name='Кто загружает новую редакцию')
    keep_versions = models.IntegerField(
        default=0,
        verbose_name='Сколько редакций хранить',
        help_text='0 или меньше — хранить все редакции. Текущая и утверждённая редакции сохраняются всегда.',
    )

    class Meta:
        verbose_name = 'Профиль жизненного цикла'
        verbose_name_plural = 'Профили жизненного цикла'

    def __str__(self) -> str:
        return self.document_type


class DocumentLifecycleStatus(models.Model):
    profile = models.ForeignKey(
        DocumentLifecycleProfile,
        on_delete=models.CASCADE,
        related_name='statuses',
        verbose_name='Профиль',
    )
    code = models.CharField(max_length=32, choices=VersionStatus.choices, verbose_name='Код')
    label = models.CharField(max_length=120, verbose_name='Подпись')
    position = models.PositiveIntegerField(default=0, verbose_name='Порядок')

    class Meta:
        verbose_name = 'Статус профиля'
        verbose_name_plural = 'Статусы профиля'
        ordering = ['position', 'id']
        constraints = [
            models.UniqueConstraint(fields=['profile', 'code'], name='uniq_lifecycle_status_code'),
        ]


class DocumentLifecycleTransition(models.Model):
    profile = models.ForeignKey(
        DocumentLifecycleProfile,
        on_delete=models.CASCADE,
        related_name='transitions',
        verbose_name='Профиль',
    )
    action = models.CharField(max_length=64, verbose_name='Действие')
    label = models.CharField(max_length=120, blank=True, default='', verbose_name='Подпись')
    from_status = models.CharField(max_length=32, verbose_name='Из статуса')
    to_status = models.CharField(max_length=32, verbose_name='В статус')
    roles = models.JSONField(default=list, blank=True, verbose_name='Роли')
    requires_comment = models.BooleanField(default=False, verbose_name='Комментарий обязателен')
    enabled = models.BooleanField(default=True, verbose_name='Включён')

    class Meta:
        verbose_name = 'Переход профиля'
        verbose_name_plural = 'Переходы профиля'
        constraints = [
            models.UniqueConstraint(
                fields=['profile', 'from_status', 'to_status'],
                name='uniq_lifecycle_transition_pair',
            ),
        ]


class FixRequestStatus(models.TextChoices):
    OPEN = 'open', 'Открыт'
    ANSWERED = 'answered', 'Исправлен'
    INSISTED = 'insisted', 'Повторно отправлен без изменений'


class FixRequest(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    document = models.ForeignKey(Document, on_delete=models.CASCADE, related_name='fix_requests')
    source_version = models.ForeignKey(
        DocumentVersion,
        on_delete=models.CASCADE,
        related_name='fix_requests',
    )
    requester_id = models.IntegerField(verbose_name='Кто отправил на доработку')
    requester_employee = models.ForeignKey(
        'employees.Employee',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='fix_requests',
        verbose_name='Кто отправил на доработку (сотрудник)',
    )
    comment = models.TextField(blank=True, default='', verbose_name='Замечание')
    status = models.CharField(
        max_length=16,
        choices=FixRequestStatus.choices,
        default=FixRequestStatus.OPEN,
        verbose_name='Состояние',
    )
    response_version = models.ForeignKey(
        DocumentVersion,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='fix_responses',
        verbose_name='Редакция с исправлениями',
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Создан')

    class Meta:
        verbose_name = 'Запрос на доработку'
        verbose_name_plural = 'Запросы на доработку'


class DocumentKind(models.Model):
    """Вид документа. Если в таблице есть записи, реестр читает их, а не settings."""

    code = models.CharField(max_length=80, unique=True, verbose_name='Код')
    label = models.CharField(max_length=120, verbose_name='Название')
    label_plural = models.CharField(max_length=120, blank=True, default='', verbose_name='Название во множественном числе')
    file_extensions = models.JSONField(default=list, blank=True, verbose_name='Расширения файлов')
    naming_strategy = models.CharField(max_length=40, default='filename', verbose_name='Стратегия имени')
    metadata_extractor = models.CharField(max_length=40, blank=True, default='', verbose_name='Разбор файла')
    position = models.PositiveIntegerField(default=0, verbose_name='Порядок')

    class Meta:
        verbose_name = 'Вид документа'
        verbose_name_plural = 'Виды документов'
        ordering = ['position', 'code']

    def __str__(self) -> str:
        return self.label or self.code


class DocumentKindSlot(models.Model):
    """Слот связанного документа у главного вида."""

    parent = models.ForeignKey(
        DocumentKind,
        on_delete=models.CASCADE,
        related_name='slots',
        verbose_name='Главный вид',
    )
    code = models.CharField(max_length=80, verbose_name='Вид связанного документа')
    anchor = models.CharField(
        max_length=16,
        choices=(('document', 'Весь документ'), ('edition', 'Редакция')),
        default='document',
        verbose_name='К чему привязан',
    )
    cardinality = models.CharField(
        max_length=8,
        choices=(('0..1', 'Не больше одного'), ('0..n', 'Несколько'), ('1', 'Ровно один')),
        default='0..n',
        verbose_name='Сколько можно привязать',
    )
    generator = models.CharField(max_length=80, blank=True, default='', verbose_name='Генератор')
    delete_with_parent = models.BooleanField(
        default=True,
        verbose_name='Удалять вместе с главным документом',
    )

    class Meta:
        verbose_name = 'Слот связанного документа'
        verbose_name_plural = 'Слоты связанных документов'
        constraints = [
            models.UniqueConstraint(fields=['parent', 'code'], name='uniq_document_kind_slot'),
        ]

    def __str__(self) -> str:
        return f'{self.parent_id}: {self.code}'


class DocumentTypeStrategy(models.Model):
    document_type = models.CharField(max_length=80, unique=True, verbose_name='Тип документа')
    naming_strategy_key = models.CharField(max_length=120, verbose_name='Стратегия именования')
    rename_policy_key = models.CharField(max_length=120, blank=True, default='')
    metadata_extractor_key = models.CharField(max_length=120, blank=True, default='')

    class Meta:
        verbose_name = 'Стратегия типа документа'
        verbose_name_plural = 'Стратегии типов документов'


class DocumentRelation(TimestampedModel):
    """Связь компаньона с главным документом (и опционально с редакцией)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    source_document = models.ForeignKey(
        Document,
        on_delete=models.CASCADE,
        related_name='relations_as_companion',
        verbose_name='Компаньон',
    )
    target_document = models.ForeignKey(
        Document,
        on_delete=models.CASCADE,
        related_name='relations_as_primary',
        verbose_name='Главный документ',
    )
    target_version = models.ForeignKey(
        DocumentVersion,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='companion_relations',
        verbose_name='Редакция-якорь',
    )
    slot_code = models.CharField(max_length=80, db_index=True, verbose_name='Слот')
    is_current = models.BooleanField(default=True, db_index=True, verbose_name='Текущая связь')
    trashed_with_primary = models.BooleanField(
        default=False,
        verbose_name='В корзине вместе с главным',
    )
    status_before_trash = models.CharField(
        max_length=32,
        blank=True,
        default='',
        verbose_name='Статус до корзины',
    )

    class Meta:
        verbose_name = 'Связь документа'
        verbose_name_plural = 'Связи документов'
        indexes = [
            models.Index(fields=['target_document', 'slot_code', 'is_current']),
            models.Index(fields=['source_document', 'is_current']),
        ]

    def __str__(self) -> str:
        return f'{self.slot_code}: {self.source_document_id} → {self.target_document_id}'


class StorageShareLink(TimestampedModel):
    """Кэш публичной ссылки Nextcloud на файл редакции (режим direct)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    storage_key = models.CharField(max_length=512, unique=True, db_index=True, verbose_name='Ключ хранения')
    share_id = models.CharField(max_length=64, verbose_name='ID ссылки Nextcloud')
    token = models.CharField(max_length=128, verbose_name='Токен')
    url = models.TextField(verbose_name='URL скачивания')
    expires_at = models.DateTimeField(db_index=True, verbose_name='Действует до')

    class Meta:
        verbose_name = 'Ссылка скачивания хранилища'
        verbose_name_plural = 'Ссылки скачивания хранилища'

    def __str__(self) -> str:
        return f'{self.storage_key} → {self.token}'
