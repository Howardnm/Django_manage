"""牌号 + 色号联合唯一，SAP 物料号仍全局唯一。"""
from django.db import IntegrityError, transaction
from django.test import TestCase

from app_material.forms import MaterialForm
from app_material.models import MaterialLibrary, MaterialType


class MaterialGradeNameUniquenessTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.material_type = MaterialType.objects.create(name="工程塑料")
        cls.existing = MaterialLibrary.objects.create(
            grade_name="PA66-A",
            sap_material_code="SAP-A",
            category=cls.material_type,
        )

    def test_same_grade_different_color_allowed(self):
        other = MaterialLibrary.objects.create(
            grade_name="PA66-A",
            material_color_code="BK001",
            sap_material_code="SAP-A2",
            category=self.material_type,
        )
        self.assertEqual(
            MaterialLibrary.objects.filter(grade_name="PA66-A").count(), 2,
        )
        self.assertIn("SAP-A2", str(other))

    def test_same_grade_and_color_rejected(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            MaterialLibrary.objects.create(
                grade_name="PA66-A",
                material_color_code="",
                sap_material_code="SAP-A2",
                category=self.material_type,
            )

    def test_same_sap_rejected(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            MaterialLibrary.objects.create(
                grade_name="PA66-Other",
                sap_material_code="SAP-A",
                category=self.material_type,
            )

    def _form(self, **overrides):
        data = {
            "grade_name": "PA66-A",
            "sap_material_code": "SAP-NEW",
            "category": self.material_type.pk,
        }
        data.update(overrides)
        return MaterialForm(data=data)

    def test_form_allows_same_grade_different_color(self):
        form = self._form(material_color_code="WH001")
        self.assertTrue(form.is_valid(), form.errors)

    def test_form_rejects_same_grade_and_blank_color(self):
        form = self._form()
        self.assertFalse(form.is_valid())
        self.assertIn("该材料牌号与色号的组合已存在。", form.non_field_errors())

    def test_form_rejects_same_grade_and_color_ignoring_case_and_space(self):
        self.existing.material_color_code = "BK001"
        self.existing.save(update_fields=["material_color_code"])
        form = self._form(grade_name=" pa66-a ", material_color_code=" bk001 ")
        self.assertFalse(form.is_valid())
        self.assertIn("该材料牌号与色号的组合已存在。", form.non_field_errors())

    def test_form_allows_editing_same_grade_and_color(self):
        form = MaterialForm(
            data={
                "grade_name": "PA66-A",
                "sap_material_code": "SAP-A",
                "category": self.material_type.pk,
            },
            instance=self.existing,
        )
        self.assertTrue(form.is_valid(), form.errors)

    def test_form_rejects_duplicate_sap_case_insensitively(self):
        form = self._form(sap_material_code=" sap-a ")
        self.assertFalse(form.is_valid())
        self.assertIn("sap_material_code", form.errors)
