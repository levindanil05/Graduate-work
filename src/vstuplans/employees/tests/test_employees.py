from __future__ import annotations

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase, override_settings

from accounts.roles import Role
from employees.models import Employee
from employees.services import (
    get_or_create_employee,
    record_removal_vote,
    rename_employee,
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
