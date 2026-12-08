"""配方详情和配方过程的 BOM 展示卡片复制卡片上的数字。"""

from django.urls import reverse

from app_formula.models import FormulaBOM
from app_raw_material.tests.test_bom_stock_pages import BomStockPageTests


class BomClipboardPageTests(BomStockPageTests):

    def test_detail_copies_smart_decimal_parts(self):
        page = self.client.get(reverse('formula_detail', kwargs={'pk': self.formula.pk}))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, '复制到粘贴板')
        lines = page.context['bom_clipboard_text'].splitlines()
        self.assertEqual(
            [line.split('\t') for line in lines],
            [
                ['A01005000022', 'STK-DOWN STK-DOWN', '2.50'],
                ['A01005000024', 'STK-NONE STK-NONE', '2.50'],
                ['A01005000021', 'STK-ROUND STK-ROUND', '2.50'],
                ['A01005000023', 'STK-ZERO STK-ZERO', '2.50'],
            ],
        )

    def test_process_page_copies_main_parts_and_powder_parts(self):
        url = reverse('project_formula_process', kwargs={'pk': self.project.pk})
        page = self.client.get(f'{url}?stage=RND&round=1&formula_id={self.formula.pk}')
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page.content.decode().count('复制到粘贴板'), 2)
        self.assertEqual(
            page.context['bom_clipboard_main'].splitlines()[0].split('\t')[2],
            '2.50',
        )
        powder = page.context['bom_clipboard_powder'].splitlines()
        self.assertTrue(powder)
        self.assertTrue(all(line.split('\t')[2] == '2.5' for line in powder))
        self.assertIn('A01005000021\tSTK-ROUND STK-ROUND\t2.5', page.context['bom_clipboard_powder'])

    def test_group_mode_detail_copies_alt_columns(self):
        self.formula.is_group_mode = True
        self.formula.save(update_fields=['is_group_mode'])
        FormulaBOM.objects.filter(formula=self.formula, raw_material=self.down).update(
            alt_group='A', alt_strategy='2', alt_priority=2,
        )
        FormulaBOM.objects.filter(formula=self.formula, raw_material=self.rounded).update(
            alt_group='A', alt_strategy='2', alt_priority=1,
        )
        page = self.client.get(reverse('formula_detail', kwargs={'pk': self.formula.pk}))
        lines = [line.split('\t') for line in page.context['bom_clipboard_text'].splitlines()]
        # 组跟优先级 1 的 STK-ROUND 走，STK-DOWN 贴在它后面，不按自己的名称排到最前。
        self.assertEqual(lines, [
            ['A01005000024', 'STK-NONE STK-NONE', '2.50', '', '', '', ''],
            ['A01005000021', 'STK-ROUND STK-ROUND', '2.50', 'A', '100%检查', '1', ''],
            ['A01005000022', 'STK-DOWN STK-DOWN', '2.50', 'A', '100%检查', '2', ''],
            ['A01005000023', 'STK-ZERO STK-ZERO', '2.50', '', '', '', ''],
        ])
