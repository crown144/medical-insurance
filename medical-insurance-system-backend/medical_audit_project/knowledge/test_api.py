import csv
import io

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APITestCase

from accounts.auth import build_access_token
from accounts.models import AccountProfile
from .catalog import FIELDS
from .models import KnowledgeRecord


EXAMPLES = {
    'items': dict(code='X001', name='测试项目', description='项目说明', price1='10.05'),
    'drugs': dict(drugCode='X001', regName='测试注册药品', insuranceName='目录名称'),
    'icd': dict(diagnosisCode='X001', diagnosisName='测试诊断', chapterName='章节'),
    'operations': dict(code='X001', name='测试操作', department='外科', mainCode='主操作'),
    'vectors': dict(content='测试内容', knowledgeType='医保药品', vector='[0.1, -0.01, 1]',
                    effectiveTime='2024-02-29'),
}


class KnowledgeAPITests(APITestCase):
    def setUp(self):
        self.admin = self.login_as('admin')

    def login_as(self, role):
        user = get_user_model().objects.create_user(username=role)
        AccountProfile.objects.create(user=user, role=role)
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {build_access_token(user)}')
        return user

    def post_row(self, kind, **kwargs):
        response = self.client.post('/api/knowledge/' + kind + '/', {**EXAMPLES[kind], **kwargs}, format='json')
        self.assertEqual(response.status_code, 201, response.content)
        return response.json()

    def test_all_collections_round_trip(self):
        for kind, fields in EXAMPLES.items():
            with self.subTest(kind=kind):
                url = f'/api/knowledge/{kind}/'
                obj = self.post_row(kind, id='', source='不可信来源')
                self.assertEqual(set(obj), {'id', 'source', *FIELDS[kind]})
                self.assertEqual(obj['source'], '手工新增')
                self.assertEqual({k: obj[k] for k in fields}, fields)
                response = self.client.get(url)
                self.assertEqual(response.json(), {'results': [obj], 'count': 1, 'can_manage': True})
                self.assertIn('no-store', response['Cache-Control'])
                detail = url + obj['id'] + '/'
                self.assertEqual(self.client.get(detail).json(), obj)
                obj[next(iter(fields))] += 'a'
                if kind == 'vectors':
                    obj['vector'] = ''
                self.assertEqual(self.client.put(detail, obj, format='json').json(), obj)
                self.assertEqual(self.client.get(detail).json(), obj)
                self.assertEqual(self.client.delete(detail).status_code, 204)
                self.assertEqual(self.client.get(detail).status_code, 404)
                self.assertEqual(self.client.get(url).json()['count'], 0)

    def test_access_control_for_normal_developer_inactive_and_anonymous(self):
        row = self.post_row('items')
        url = '/api/knowledge/items/'
        detail = url + row['id'] + '/'
        for role in ('normal', 'developer'):
            user = self.login_as(role)
            self.assertFalse(self.client.get(url).json()['can_manage'])
            self.assertEqual(self.client.get(detail).json(), row)
            responses = [
                self.client.post(url, EXAMPLES['items'], format='json'),
                self.client.post(url + 'import/', {}),
                self.client.post(url + 'bulk-delete/', {'ids': [row['id']]}, format='json'),
                self.client.put(detail, row, format='json'),
                self.client.patch(detail, {'name': '越权'}, format='json'),
                self.client.delete(detail),
            ]
            self.assertEqual([r.status_code for r in responses], [403] * 6)
            self.assertEqual(self.client.get(detail).json(), row)
            user.is_active = False
            user.save()
            self.assertEqual(self.client.get(url).status_code, 401)
        self.client.credentials()
        self.assertEqual(self.client.get(url).status_code, 401)
        self.assertEqual(self.client.get(url + 'template/').status_code, 401)
        self.assertEqual(self.client.post(url, {}).status_code, 401)

    def test_search_and_paging_are_limited_to_the_requested_collection(self):
        for i in range(5):
            self.post_row('items', chargeCode=f'F00{i}', categoryLarge='医学影像', name='造影%_')
        self.post_row('drugs', regName='医学影像')
        self.post_row('items', code='G01')
        url = '/api/knowledge/items/'
        first = self.client.get(url, {'search': ' 医学影像 ', 'page_size': 3}).json()
        second = self.client.get(url, {'search': ' 医学影像 ', 'page_size': 3, 'page': 2}).json()
        self.assertEqual(first['count'], 5)
        self.assertEqual(len(first['results']), 3)
        self.assertEqual(len(second['results']), 2)
        self.assertEqual(len({r['id'] for r in first['results'] + second['results']}), 5)
        for search, total in [('f001', 1), ('x001', 5), ('%_', 5), ('g01', 1), ('医学_', 0)]:
            self.assertEqual(self.client.get(url, {'search': search}).json()['count'], total)
        for bad in [{'page_size': 101}, {'page': -1}, {'page': 'x'}, {'search': 'x' * 201}]:
            self.assertEqual(self.client.get(url, bad).status_code, 400)
        self.assertEqual(self.client.get(url, {'page': 80}).json()['results'], [])
        self.assertEqual(self.client.get('/api/knowledge/other/').status_code, 404)

    def test_duplicate_and_invalid_updates_leave_original_unchanged(self):
        row = self.post_row('items', chargeCode='S1')
        self.post_row('items', chargeCode='S2')
        url = '/api/knowledge/items/'
        detail = url + row['id'] + '/'
        self.assertEqual(self.client.post(url, row, format='json').status_code, 400)
        for change, status in [
            ({'id': 'abc'}, 400), ({'name': ' '}, 400), ({'name': '\x00'}, 400),
            ({'price2': '-1'}, 400), ({'chargeCode': 'S2'}, 409), ({'kind': 'drugs'}, 400),
            ({'price1': []}, 400), ({'chargeCode': '0' * 129}, 400),
        ]:
            res = self.client.patch(detail, change, format='json')
            self.assertEqual(res.status_code, status, res.content)
            self.assertIn('detail', res.json())
            self.assertEqual(self.client.get(detail).json(), row)
        update = self.client.patch(detail, {'name': '新名称'}, format='json').json()
        self.assertEqual(update, {**row, 'name': '新名称'})
        self.assertEqual(self.client.get(url, {'search': '新名称'}).json()['results'], [update])

    def test_required_fields_and_atomic_deletion_across_kinds(self):
        for kind in EXAMPLES:
            url = f'/api/knowledge/{kind}/'
            self.assertEqual(self.client.post(url, {}, format='json').status_code, 400)
            self.post_row(kind)
            self.assertEqual(self.client.post(url, EXAMPLES[kind], format='json').status_code, 409)
        drug_id = KnowledgeRecord.objects.get(kind='drugs').pk
        row_id = KnowledgeRecord.objects.get(kind='icd').pk
        url = '/api/knowledge/icd/'
        self.assertEqual(self.client.delete(url + drug_id + '/').status_code, 404)
        self.assertEqual(self.client.get(url + drug_id + '/').status_code, 404)
        for ids, status in [([], 400), ([row_id, row_id], 400), ([1], 400), ([row_id, drug_id], 404)]:
            res = self.client.post(url + 'bulk-delete/', {'ids': ids}, format='json')
            self.assertEqual(res.status_code, status)
            self.assertEqual(KnowledgeRecord.objects.count(), 5)
        second = self.post_row('icd', diagnosisCode='002')
        res = self.client.post(url + 'bulk-delete/', {'ids': [row_id, second['id']]}, format='json')
        self.assertEqual(res.json(), {'deleted': 2})
        self.assertEqual(self.client.get(url).json()['count'], 0)
        self.assertEqual(KnowledgeRecord.objects.count(), 4)

    def test_vector_validation_and_id_search(self):
        url = '/api/knowledge/vectors/'
        for invalid in ['[]', '[true]', '[1e500]', '[NaN]', '[1, ...]', '[["x"]]', '[0,' * 2000, '[1,' * 8200]:
            res = self.client.post(url, {**EXAMPLES['vectors'], 'vector': invalid}, format='json')
            self.assertEqual(res.status_code, 400)
        for change in [{'effectiveTime': '2026-02-29'}, {'knowledgeType': '其他'}]:
            res = self.client.post(url, {**EXAMPLES['vectors'], **change}, format='json')
            self.assertEqual(res.status_code, 400)
        row = self.post_row('vectors')
        self.assertTrue(row['id'].startswith('VEC-'))
        detail = url + row['id'] + '/'
        self.assertEqual(self.client.patch(detail, {'content': '新内容'}, format='json').status_code, 400)
        updated = self.client.patch(detail, {'content': '新内容', 'vector': ''}, format='json').json()
        self.assertEqual(updated['vector'], '')
        self.assertEqual(self.client.get(url, {'search': row['id']}).json()['results'], [updated])

    def test_csv_templates_and_insert_only_import(self):
        for kind, data in EXAMPLES.items():
            url = f'/api/knowledge/{kind}/'
            template = self.client.get(url + 'template/')
            self.assertTrue(template.content.startswith(b'\xef\xbb\xbf'))
            self.assertTrue(template['Content-Type'].startswith('text/csv'))
            body = io.StringIO(template.content.decode('utf-8-sig'))
            self.assertEqual(next(csv.reader(body)), list(FIELDS[kind].values()))
            body.seek(0, 2)
            csv.writer(body).writerow([data.get(k, '') for k in FIELDS[kind]])
            file = SimpleUploadedFile('template.csv', body.getvalue().encode('utf-8-sig'))
            response = self.client.post(url + 'import/', {'file': file})
            self.assertEqual(response.status_code, 201, response.content)
            self.assertEqual(response.json(), {'created': 1})
            actual = self.client.get(url).json()['results'][0]
            self.assertEqual(actual['source'], 'CSV 导入')
            self.assertEqual({k: actual[k] for k in data}, data)

    def test_csv_file_errors_rollback_every_row(self):
        self.post_row('icd')
        url = '/api/knowledge/icd/import/'
        valid = '诊断代码,诊断名称\n001,中文\n'.encode()
        for content in [
            valid + b'X001,already there', valid + b'001,duplicate', valid + b',missing',
            valid + b'009,unexpected,extra', b'\xff', b'x' * (5 * 1024 * 1024 + 1),
            b'diagnosisCode,diagnosisCode\nA,B\n', b'bad,header\nA,B', b'',
            valid + b''.join(f'{i},ok\n'.encode() for i in range(5000)),
        ]:
            res = self.client.post(url, {'file': SimpleUploadedFile('input.csv', content)})
            self.assertEqual(res.status_code, 400, res.content)
            self.assertIsInstance(res.json()['detail'], str)
            self.assertEqual(KnowledgeRecord.objects.count(), 1)
        self.assertEqual(self.client.post(url, {'file': SimpleUploadedFile('x.csv', valid)}).status_code, 201)
        self.assertEqual(KnowledgeRecord.objects.get(identity='001').kind, 'icd')
