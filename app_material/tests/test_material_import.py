"""新增页「导入数据」预填不能丢字段，测试项目必须出现在下拉里。"""

from decimal import Decimal

from django.urls import reverse

from app_material.models.material import MaterialCharacteristic
from app_material.models import (
    ApplicationScenario, MaterialDataPoint, MaterialLibrary, MaterialProcessingCondition,
)
from app_material.tests.test_form_error_feedback import MaterialFormErrorFeedbackBase


PROCESSING = {
    'melt_temp_value': '220℃',
    'melt_temp_range': '210℃ - 230℃',
    'barrel_rear_value': '190℃',
    'barrel_rear_range': '180℃ - 200℃',
    'barrel_center_value': '200℃',
    'barrel_center_range': '190℃ - 210℃',
    'barrel_front_value': '210℃',
    'barrel_front_range': '200℃ - 220℃',
    'mold_temp_value': '60℃',
    'mold_temp_range': '40℃ - 70℃',
    'temp_limit_value': '240℃',
    'temp_limit_range': '240℃',
    'injection_speed_value': '低速到中速',
    'injection_speed_range': '低-中',
    'pre_dry_value': '80~90℃, 3h',
    'pre_dry_range': '3h',
}


class MaterialImportPrepareTests(MaterialFormErrorFeedbackBase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        category = cls.test_config.category
        cls.text_config = category.testconfig_set.create(
            name='外观', standard='目视', order=2, data_type='TEXT',
        )
        cls.select_config = category.testconfig_set.create(
            name='阻燃结果', standard='UL94', order=3, data_type='SELECT',
            options_config='HB,V-0,V-2',
        )
        cls.scenario = ApplicationScenario.objects.create(name='汽车内饰')
        cls.characteristic = MaterialCharacteristic.objects.create(name='高流动')

    def setUp(self):
        super().setUp()
        self.source = MaterialLibrary.objects.create(
            grade_name='SRC-GRADE', manufacturer='广东基地', sap_material_code='SAP-SRC-1',
            category=self.material_type, creator=self.user, is_published=True,
            flammability='V-0', material_color_code='BK001', material_color_name='哑光黑',
            pantone_code='PANTONE 19-4052', rgb_value='#112233', description='高流动阻燃',
        )
        self.source.scenarios.add(self.scenario)
        self.source.characteristics.add(self.characteristic)
        MaterialProcessingCondition.objects.create(material=self.source, **PROCESSING)
        MaterialDataPoint.objects.create(
            material=self.source, test_config=self.test_config,
            value=Decimal('12.5000'), min_value=Decimal('10'), max_value=Decimal('15'),
            remark='num-note',
        )
        MaterialDataPoint.objects.create(
            material=self.source, test_config=self.text_config,
            value_text='通过', min_value_text='低', max_value_text='高', remark='text-note',
        )
        MaterialDataPoint.objects.create(
            material=self.source, test_config=self.select_config,
            value_text='V-0', min_value_text='HB', max_value_text='V-2', remark='sel-note',
        )

    def _open_prefilled_page(self):
        resp = self.client.post(reverse('material_import_prepare'), {
            'source_material_id': self.source.pk,
        })
        # 默认会再请求一次跳转目标，那次 GET 会把 session 预填消费掉。
        self.assertRedirects(resp, reverse('material_add'), fetch_redirect_response=False)
        page = self.client.get(reverse('material_add'))
        self.assertEqual(page.status_code, 200)
        return page

    def test_prefill_keeps_rows_and_selects_test_configs(self):
        page = self._open_prefilled_page()
        html = page.content.decode()
        formset = list(page.context['data_formset'].forms)
        self.assertEqual(len(formset), 6)

        filled = [form for form in formset if form['test_config'].value()]
        self.assertEqual(
            [int(form['test_config'].value()) for form in filled],
            [self.test_config.pk, self.text_config.pk, self.select_config.pk],
        )
        for config in (self.test_config, self.text_config, self.select_config):
            self.assertIn(f'value="{config.pk}" selected', html)

        number_form, text_form, select_form = filled
        self.assertEqual(number_form['value'].value(), Decimal('12.5000'))
        self.assertEqual(number_form['min_value'].value(), Decimal('10'))
        self.assertEqual(number_form['max_value'].value(), Decimal('15'))
        self.assertEqual(number_form['remark'].value(), 'num-note')

        self.assertEqual(text_form['value_text'].value(), '通过')
        self.assertEqual(text_form['min_value_text'].value(), '低')
        self.assertEqual(text_form['max_value_text'].value(), '高')
        self.assertIn('display:block', text_form['value_text'].field.widget.attrs['style'])

        select_html = str(select_form['value_select'])
        self.assertIn('value="V-0" selected', select_html)
        self.assertIn('value="HB" selected', str(select_form['min_value_select']))
        self.assertIn('value="V-2" selected', str(select_form['max_value_select']))
        self.assertIn('display:block', select_form['value_select'].field.widget.attrs['style'])

        form = page.context['form']
        self.assertEqual(form['category'].value(), self.material_type.pk)
        self.assertEqual(form['flammability'].value(), 'V-0')
        self.assertEqual(form['material_color_code'].value(), 'BK001')
        self.assertEqual(form['material_color_name'].value(), '哑光黑')
        self.assertEqual(form['pantone_code'].value(), 'PANTONE 19-4052')
        self.assertEqual(form['rgb_value'].value(), '#112233')
        self.assertEqual(form['description'].value(), '高流动阻燃')
        self.assertEqual([int(pk) for pk in form['scenarios'].value()], [self.scenario.pk])
        self.assertEqual([int(pk) for pk in form['characteristics'].value()], [self.characteristic.pk])
        self.assertFalse(form['grade_name'].value())
        self.assertFalse(form['manufacturer'].value())
        self.assertFalse(form['sap_material_code'].value())
        self.assertFalse(form['is_published'].value())

        processing = page.context['processing_form']
        for name, value in PROCESSING.items():
            self.assertEqual(processing[name].value(), value)

    def test_saving_prefilled_data_does_not_drop_or_touch_source(self):
        self._open_prefilled_page()
        payload = {
            'grade_name': 'NEW-GRADE',
            'manufacturer': '',
            'sap_material_code': 'SAP-NEW-1',
            'category': self.material_type.pk,
            'flammability': 'V-0',
            'material_color_code': 'BK001',
            'material_color_name': '哑光黑',
            'pantone_code': 'PANTONE 19-4052',
            'rgb_value': '#112233',
            'description': '高流动阻燃',
            'scenarios': [self.scenario.pk],
            'characteristics': [self.characteristic.pk],
            'properties-TOTAL_FORMS': '3',
            'properties-INITIAL_FORMS': '0',
            'properties-MIN_NUM_FORMS': '0',
            'properties-MAX_NUM_FORMS': '1000',
            'properties-0-id': '',
            'properties-0-test_config': self.test_config.pk,
            'properties-0-value': '12.5000',
            'properties-0-value_text': '',
            'properties-0-min_value': '10',
            'properties-0-max_value': '15',
            'properties-0-min_value_text': '',
            'properties-0-max_value_text': '',
            'properties-0-remark': 'num-note',
            'properties-1-id': '',
            'properties-1-test_config': self.text_config.pk,
            'properties-1-value': '',
            'properties-1-value_text': '通过',
            'properties-1-min_value': '',
            'properties-1-max_value': '',
            'properties-1-min_value_text': '低',
            'properties-1-max_value_text': '高',
            'properties-1-remark': 'text-note',
            'properties-2-id': '',
            'properties-2-test_config': self.select_config.pk,
            'properties-2-value': '',
            'properties-2-value_text': 'V-0',
            'properties-2-value_select': 'V-0',
            'properties-2-min_value': '',
            'properties-2-max_value': '',
            'properties-2-min_value_text': 'HB',
            'properties-2-max_value_text': 'V-2',
            'properties-2-min_value_select': 'HB',
            'properties-2-max_value_select': 'V-2',
            'properties-2-remark': 'sel-note',
            **PROCESSING,
        }
        resp = self.client.post(reverse('material_add'), payload)
        self.assertEqual(resp.status_code, 302, resp.content.decode() if resp.status_code == 200 else '')

        created = MaterialLibrary.objects.get(grade_name='NEW-GRADE')
        self.assertEqual(created.sap_material_code, 'SAP-NEW-1')
        self.assertFalse(created.is_published)
        self.assertEqual(created.material_color_code, 'BK001')
        self.assertEqual(created.description, '高流动阻燃')
        self.assertEqual(list(created.scenarios.values_list('pk', flat=True)), [self.scenario.pk])
        self.assertEqual(list(created.characteristics.values_list('pk', flat=True)), [self.characteristic.pk])
        for name, value in PROCESSING.items():
            self.assertEqual(getattr(created.processing_condition, name), value)

        points = {
            point.test_config_id: point
            for point in created.properties.all()
        }
        self.assertEqual(set(points), {self.test_config.pk, self.text_config.pk, self.select_config.pk})
        self.assertEqual(points[self.test_config.pk].value, Decimal('12.5000'))
        self.assertEqual(points[self.test_config.pk].remark, 'num-note')
        self.assertEqual(points[self.text_config.pk].value_text, '通过')
        self.assertEqual(points[self.text_config.pk].min_value_text, '低')
        self.assertEqual(points[self.select_config.pk].value_text, 'V-0')
        self.assertEqual(points[self.select_config.pk].min_value_text, 'HB')
        self.assertEqual(points[self.select_config.pk].max_value_text, 'V-2')

        self.source.refresh_from_db()
        self.assertEqual(self.source.grade_name, 'SRC-GRADE')
        self.assertTrue(self.source.is_published)
        self.assertEqual(self.source.properties.count(), 3)
        self.assertEqual(self.source.processing_condition.material_id, self.source.pk)
        self.assertEqual(self.source.processing_condition.melt_temp_value, '220℃')
