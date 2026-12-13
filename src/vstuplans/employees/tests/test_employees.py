from __future__ import annotations

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import RequestFactory, TestCase, override_settings

from accounts.roles import Role
from employees.models import DepartmentAccountProfile, Employee
from employees.services import (
    get_or_create_employee,
    is_multi_employee_account,
    record_removal_vote,
    rename_employee,
    resolve_acting_employee,
    sole_account_applies,
    sole_employee,
    toggle_removal_vote,
)

User = get_user_model()


class EmployeeServiceTests(TestCase):
    def setUp(self):
        self.account = User.objects.create_user(username='kafedra', password='x')
        self.other_account = User.objects.create_user(username='uo', password='x')

    def test_create_and_case_insensitive_match(self):
        first = get_or_create_employee(self.account, 'Иванов Иван Иванович')
        again = get_or_create_employee(self.account, 'иванов   иван иванович')
        self.assertEqual(first.pk, again.pk)
        self.assertEqual(Employee.objects.filter(account=self.account).count(), 1)

    def test_same_name_different_accounts_are_separate(self):
        a = get_or_create_employee(self.account, 'Петров Пётр Петрович')
        b = get_or_create_employee(self.other_account, 'Петров Пётр Петрович')
        self.assertNotEqual(a.pk, b.pk)

    def test_rename_in_place_and_conflict(self):
        emp = get_or_create_employee(self.account, 'Сидоров Сидор Сидорович')
        rename_employee(emp, 'Сидорова Анна Сидоровна')
        emp.refresh_from_db()
        self.assertEqual(emp.full_name, 'Сидорова Анна Сидоровна')
        get_or_create_employee(self.account, 'Кузнецов Олег Олегович')
        with self.assertRaises(ValueError):
            rename_employee(emp, 'кузнецов олег олегович')

    @override_settings(EMPLOYEE_REMOVAL_VOTES=2)
    def test_two_distinct_votes_remove_softly(self):
        target = get_or_create_employee(self.account, 'Удаляемый Удал Удалрович')
        voter1 = get_or_create_employee(self.account, 'Голос Один Одинова')
        voter2 = get_or_create_employee(self.account, 'Голос Два Дваова')

        removed, count = record_removal_vote(target, target)  # голос за себя считается
        self.assertFalse(removed)
        self.assertEqual(count, 1)

        removed, count = record_removal_vote(target, target)  # повторный голос не двоится
        self.assertFalse(removed)
        self.assertEqual(count, 1)

        removed, count = record_removal_vote(target, voter1)
        self.assertTrue(removed)
        self.assertEqual(count, 2)
        target.refresh_from_db()
        self.assertIsNotNone(target.deleted_at)
        # Физически запись жива — история действий не теряется.
        self.assertTrue(Employee.objects.filter(pk=target.pk).exists())
        self.assertEqual(voter2.full_name, 'Голос Два Дваова')

    @override_settings(EMPLOYEE_REMOVAL_VOTES=2)
    def test_toggle_retract_before_delete(self):
        target = get_or_create_employee(self.account, 'Цель Тоггл Тоггловна')
        voter = get_or_create_employee(self.account, 'Тоггл Тогглович Тогглов')

        state, count = toggle_removal_vote(target, voter)
        self.assertEqual(state, 'voted')
        self.assertEqual(count, 1)

        state, count = toggle_removal_vote(target, voter)
        self.assertEqual(state, 'retracted')
        self.assertEqual(count, 0)
        target.refresh_from_db()
        self.assertFalse(target.is_deleted)
        self.assertEqual(target.removal_votes.count(), 0)

    @override_settings(EMPLOYEE_REMOVAL_VOTES=2)
    def test_toggle_retract_after_delete_revives_with_other_vote(self):
        target = get_or_create_employee(self.account, 'Удалённый Тоггл Удал')
        voter = get_or_create_employee(self.account, 'Снимающий Снятие Снимавич')

        state, _ = toggle_removal_vote(target, target)  # голос за себя
        self.assertEqual(state, 'voted')
        state, count = toggle_removal_vote(target, voter)
        self.assertEqual(state, 'removed')
        self.assertEqual(count, 2)
        target.refresh_from_db()
        self.assertTrue(target.is_deleted)

        # Снимаю свой голос — сотрудник возвращается, чужой голос остаётся (1/2).
        state, count = toggle_removal_vote(target, voter)
        self.assertEqual(state, 'revived')
        self.assertEqual(count, 1)
        target.refresh_from_db()
        self.assertFalse(target.is_deleted)
        self.assertEqual(target.removal_votes.count(), 1)
        self.assertEqual(target.removal_votes.get().voter_id, target.pk)

    @override_settings(EMPLOYEE_REMOVAL_VOTES=2)
    def test_toggle_new_vote_on_deleted_rejected(self):
        target = get_or_create_employee(self.account, 'Заблокированный Заб Забович')
        voter1 = get_or_create_employee(self.account, 'Первый Голос Голосович')
        voter2 = get_or_create_employee(self.account, 'Второй Голос Голосович')
        toggle_removal_vote(target, voter1)
        toggle_removal_vote(target, voter2)
        target.refresh_from_db()
        self.assertTrue(target.is_deleted)
        third = get_or_create_employee(self.account, 'Третий Голос Голосович')
        with self.assertRaises(ValueError):
            toggle_removal_vote(target, third)

    @override_settings(EMPLOYEE_REMOVAL_VOTES=2)
    def test_revive_by_name_clears_votes(self):
        target = get_or_create_employee(self.account, 'Возвращаемый Возврат Возвратович')
        voter = get_or_create_employee(self.account, 'Голос Три Триова')
        record_removal_vote(target, voter)
        record_removal_vote(target, target)
        target.refresh_from_db()
        self.assertTrue(target.is_deleted)

        revived = get_or_create_employee(self.account, 'возвращаемый возврат возвратович')
        self.assertEqual(revived.pk, target.pk)
        self.assertFalse(revived.is_deleted)
        self.assertEqual(revived.removal_votes.count(), 0)


class EmployeeViewTests(TestCase):
    def setUp(self):
        for role in Role:
            Group.objects.get_or_create(name=role.value)
        self.account = User.objects.create_user(username='kafedra2', password='x')
        self.account.groups.add(Group.objects.get(name=Role.CURRICULUM_DEVELOPER.value))
        self.client.force_login(self.account)

    def test_who_view_creates_employee_and_sets_session(self):
        response = self.client.post(
            '/employees/',
            {'full_name': 'Новиков Никита Никитич', 'next': '/plans/'},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, '/plans/')
        employee = Employee.objects.get(account=self.account)
        self.assertEqual(employee.full_name, 'Новиков Никита Никитич')
        self.assertEqual(self.client.session.get('employee_id'), employee.pk)
        self.assertIn('recent_employee_ids', response.cookies)

    def test_list_vote_flow(self):
        target = get_or_create_employee(self.account, 'Цель Целикова')
        voter = get_or_create_employee(self.account, 'Вотинг Вотингович')
        # Представиться через реальный экран (сессия + cookie).
        self.client.post('/employees/', {'full_name': voter.full_name, 'next': '/'})
        response = self.client.post(
            '/employees/all/',
            {'action': 'vote_remove', 'employee_id': target.pk},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(target.removal_votes.count(), 1)
        target.refresh_from_db()
        self.assertFalse(target.is_deleted)

        # Повторный клик снимает мой голос.
        response = self.client.post(
            '/employees/all/',
            {'action': 'vote_remove', 'employee_id': target.pk},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(target.removal_votes.count(), 0)
        target.refresh_from_db()
        self.assertFalse(target.is_deleted)

    def test_account_menu_who_link_and_flyout_markup(self):
        response = self.client.get('/')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'account-who-link')
        self.assertContains(response, '/employees/')
        self.assertContains(response, 'account-flyout')
        self.assertContains(response, 'Сотрудники')


class SoleAccountTests(TestCase):
    """Единоличная учётка: признак снят, сотрудник один и привязан серверно."""

    def setUp(self):
        for role in Role:
            Group.objects.get_or_create(name=role.value)
        self.account = User.objects.create_user(username='soledept', password='x')
        self.account.groups.add(Group.objects.get(name=Role.CURRICULUM_DEVELOPER.value))
        DepartmentAccountProfile.objects.update_or_create(
            account=self.account, defaults={'many_employees': False}
        )
        self.client.force_login(self.account)

    def test_missing_profile_defaults_to_multi(self):
        other = User.objects.create_user(username='noprofile', password='x')
        self.assertTrue(is_multi_employee_account(other))
        self.assertIsNone(sole_employee(other))
        self.assertFalse(sole_account_applies(other))

    def test_sole_employee_bound_without_session(self):
        employee = get_or_create_employee(self.account, 'Единоличный Един Единолич')
        # У клиента только сессия входа: employee_id не выставлен, cookie недавних нет.
        self.assertIsNone(self.client.session.get('employee_id'))
        response = self.client.get('/')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Единоличный Един Единолич')
        self.assertContains(response, 'Настройки профиля')
        self.assertNotContains(response, 'account-flyout')

    def test_sole_without_employee_simplified_who_flow(self):
        response = self.client.get('/employees/')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'У этой учётки один сотрудник')
        self.assertNotContains(response, 'Недавние в этом браузере')

        response = self.client.post(
            '/employees/',
            {'full_name': 'Первый Единственный Единолич', 'next': '/'},
        )
        self.assertEqual(response.status_code, 302)
        employee = Employee.objects.get(account=self.account)
        self.assertEqual(employee.full_name, 'Первый Единственный Единолич')

        # Дальше сотрудник подхватывается сам, представление не нужно.
        response = self.client.get('/')
        self.assertContains(response, 'Первый Единственный Единолич')

    def test_resolve_acting_employee_ignores_other_name(self):
        sole = get_or_create_employee(self.account, 'Главный Единственный Глав')
        request = RequestFactory().post(
            '/doc/x/', {'acting_employee_name': 'Чужой Человек Чужой'}
        )
        request.user = self.account
        request.session = {}

        result = resolve_acting_employee(request)

        self.assertEqual(result.pk, sole.pk)
        self.assertEqual(Employee.objects.filter(account=self.account).count(), 1)

    def test_sole_list_blocks_switch_and_vote_but_allows_rename(self):
        employee = get_or_create_employee(self.account, 'Старое Имя Старого')
        response = self.client.post(
            '/employees/all/',
            {'action': 'vote_remove', 'employee_id': employee.pk},
        )
        self.assertEqual(response.status_code, 302)
        employee.refresh_from_db()
        self.assertFalse(employee.is_deleted)
        self.assertEqual(employee.removal_votes.count(), 0)

        response = self.client.post(
            '/employees/all/',
            {'action': 'rename', 'employee_id': employee.pk, 'full_name': 'Новое Имя Нового'},
        )
        self.assertEqual(response.status_code, 302)
        employee.refresh_from_db()
        self.assertEqual(employee.full_name, 'Новое Имя Нового')

        response = self.client.get('/employees/all/')
        self.assertContains(response, 'Новое Имя Нового')
        self.assertNotContains(response, 'Голос за удаление')

    def test_sole_flag_with_two_employees_falls_back_to_multi(self):
        get_or_create_employee(self.account, 'Первый Два Два')
        get_or_create_employee(self.account, 'Второй Два Два')
        self.assertFalse(sole_account_applies(self.account))
        self.assertIsNone(sole_employee(self.account))

        response = self.client.get('/')
        self.assertContains(response, 'account-flyout')
        self.assertContains(response, 'Сотрудники')


class DepartmentProfileAdminTests(TestCase):
    def setUp(self):
        self.superuser = User.objects.create_user(
            username='siteadmin', password='x', is_staff=True, is_superuser=True
        )
        self.client.force_login(self.superuser)

    def test_new_user_gets_department_profile_automatically(self):
        user = User.objects.create_user(username='freshdept', password='x')
        profile = DepartmentAccountProfile.objects.get(account=user)
        self.assertTrue(profile.many_employees)

    def test_users_admin_shows_many_employees_column(self):
        sole_user = User.objects.create_user(username='soledept2', password='x')
        DepartmentAccountProfile.objects.filter(account=sole_user).update(many_employees=False)
        response = self.client.get('/admin/auth/user/')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Несколько сотрудников')
        self.assertContains(response, 'soledept2')

    def test_users_admin_inline_toggles_many_employees(self):
        user = User.objects.create_user(username='toggledept', password='x')
        profile = user.department_profile
        url = f'/admin/auth/user/{user.pk}/change/'
        page = self.client.get(url)
        self.assertContains(page, 'Подразделение с несколькими сотрудниками')
        response = self.client.post(url, {
            'username': user.username,
            'date_joined_0': user.date_joined.strftime('%Y-%m-%d'),
            'date_joined_1': user.date_joined.strftime('%H:%M:%S'),
            '_save': 'Save',
            'department_profile-TOTAL_FORMS': '1',
            'department_profile-INITIAL_FORMS': '1',
            'department_profile-MIN_NUM_FORMS': '0',
            'department_profile-MAX_NUM_FORMS': '1000',
            'department_profile-0-id': str(profile.pk),
            'department_profile-0-account': str(user.pk),
        })
        self.assertEqual(response.status_code, 302)
        profile.refresh_from_db()
        self.assertFalse(profile.many_employees)
