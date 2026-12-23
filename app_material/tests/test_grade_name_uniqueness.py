"""牌号允许多条、SAP 物料号仍全局唯一。"""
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

    def test_same_grade_with_different_sap_allowed(self):
        other = MaterialLibrary.objects.create(
            grade_name="PA66-A",
            sap_material_code="SAP-A2",
            category=self.material_type,
        )
        self.assertEqual(
            MaterialLibrary.objects.filter(grade_name="PA66-A").count(), 2,
        )
        self.assertIn("SAP-A2", str(other))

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

    def test_form_allows_same_grade_new_sap(self):
        form = self._form()
        self.assertTrue(form.is_valid(), form.errors)

    def test_form_rejects_duplicate_sap_case_insensitively(self):
        form = self._form(sap_material_code=" sap-a ")
        self.assertFalse(form.is_valid())
        self.assertIn("sap_material_code", form.errors)
