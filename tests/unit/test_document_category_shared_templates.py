from unittest.mock import Mock, patch

from django.contrib.auth.models import AnonymousUser, User
from django.test import RequestFactory, SimpleTestCase
from django.urls import resolve, reverse


class DocumentCategoryTemplateTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.admin = User(username='fixture-admin', is_staff=True)

    def render_page(self, name, user, category_id=None):
        kwargs = {'category_id': category_id} if category_id else None
        url = reverse(f'accounts:{name}', kwargs=kwargs)
        request = self.factory.get(url)
        request.user = user
        match = resolve(url)
        return match.func(request, **match.kwargs)

    def test_dx_and_ds_lists_keep_links_and_activation_values(self):
        for prefix, database, active, heading in (
            ('', 'get_dx_connection', True, 'DX Documents'),
            ('ds_', 'get_ds_connection', 1, 'DS Documents'),
        ):
            with self.subTest(prefix=prefix):
                connection = Mock()
                cursor = connection.cursor.return_value
                cursor.description = [(name,) for name in (
                    'category_id', 'category_name', 'sort_order', 'is_active', 'category_type',
                )]
                cursor.fetchall.return_value = [('fixture-1', 'Fixture category', 1, active, 1)]
                with patch(f'apps.accounts.views.{database}', return_value=connection):
                    response = self.render_page(f'{prefix}document_categories', self.admin)

                self.assertContains(response, heading)
                self.assertContains(response, f'data-active="{active}"')
                self.assertContains(response, reverse(f'accounts:{prefix}document_category_new'))
                self.assertContains(response, reverse(
                    f'accounts:{prefix}document_category_edit', args=['fixture-1'],
                ))
                self.assertEqual("value === '1'" in response.content.decode(), bool(prefix))
                connection.close.assert_called_once()

    def test_dx_and_ds_editors_keep_create_update_delete_and_upload_routes(self):
        for prefix, database in (('', 'get_dx_connection'), ('ds_', 'get_ds_connection')):
            for category_id in (None, 'fixture-1'):
                with self.subTest(prefix=prefix, category=category_id):
                    connection = Mock()
                    cursor = connection.cursor.return_value
                    cursor.fetchone.side_effect = (
                        [(category_id, 'Fixture category', '', 1, True, '', 'fixture-doc', 1), (1,)]
                        if category_id else [(0,)]
                    )
                    name = f'{prefix}document_category_{"edit" if category_id else "new"}'
                    with patch(f'apps.accounts.views.{database}', return_value=connection):
                        response = self.render_page(name, self.admin, category_id)

                    base = reverse(f'accounts:{prefix}document_categories')
                    self.assertContains(response, base)
                    self.assertContains(response, reverse(f'accounts:{prefix}document_categories_create'))
                    self.assertContains(response, f'{base}${{categoryId}}/update/')
                    self.assertContains(response, f'{base}${{categoryId}}/delete/')
                    self.assertContains(response, f'{base}${{res.id}}/edit/')
                    self.assertContains(response, f'const isNew = {str(not category_id).lower()};')
                    if prefix:
                        self.assertContains(response, reverse('ds_document:api_upload'))
                    else:
                        self.assertNotContains(response, 'editorOpts.uploadUrl')

    def test_category_pages_require_an_admin(self):
        for prefix, database in (('', 'get_dx_connection'), ('ds_', 'get_ds_connection')):
            with patch(f'apps.accounts.views.{database}') as connection:
                for name in ('document_categories', 'document_category_new'):
                    for user in (AnonymousUser(), User(username='fixture-staff')):
                        with self.subTest(prefix=prefix, page=name, user=user):
                            self.assertEqual(self.render_page(f'{prefix}{name}', user).status_code, 302)
                connection.assert_not_called()
