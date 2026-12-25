import logging

from dataclasses import dataclass

from django.db import transaction
from django.forms import modelformset_factory
from django.views.generic import DetailView, CreateView, UpdateView, View
from django.shortcuts import redirect, get_object_or_404
from django.http import HttpResponse
from django.contrib import messages
from django.core.exceptions import PermissionDenied

from app_formula.models import LabFormula
from app_formula.views.LabFormula import formula_process_url
from app_material.models import TestConfigPackage
from app_material.services.test_configs import group_test_configs
from app_mold_injection.models import (
    MoldRequirement, MoldRequirementFormulaDetail, MoldRequirementPackage, MoldType,
)
from app_project.models import Project
from app_trial_production.mixins import (
    TrialProductionAccessMixin, TrialOrderViewAccessMixin,
    TrialOrderWriteAccessMixin, ExtrusionTaskAccessMixin,
)
from app_trial_production.models import ProductionOrder, TrialProductionConfig
from app_trial_production.forms import (
    ProductionOrderForm, ProductionOrderUpdateForm, MoldRequirementRowFormSet,
    OrderProcessParamsForm, _coerce_pk,
)
from app_trial_production.services import ProductionOrderService
from app_trial_production.utils.bom_merge import dose_row_skeleton
from common_utils.state_machine import InvalidStateTransition

logger = logging.getLogger(__name__)

_ORDER_EXTRA_FIELDS = (
    'drying_temperature', 'drying_duration', 'inner_bag_sealing',
    'injection_temperature', 'injection_pretreatment',
    'customer_due_date',
)


def _posted_or_session_pk(post, session, key):
    """隐藏域提交了就以提交值为准。空值、'None' 和非数字都视为没有关联。"""
    if key in post:
        return _coerce_pk(post.get(key))
    return _coerce_pk(session.get(key))


def _formula_project_lookup(research_project_id, project_id):
    """同一实验单号按所属项目收窄。基础研究优先，避免商业项目 id 为空时串单。"""
    if research_project_id:
        return {'research_project_id': research_project_id}
    return {'project_id': project_id}


def _existing_process_params(order):
    """一对一反查。没有子表时返回 None，而不是抛异常。"""
    if order is None or not getattr(order, 'pk', None):
        return None
    from django.core.exceptions import ObjectDoesNotExist
    try:
        return order.process_params
    except ObjectDoesNotExist:
        return None


def _build_params_form(request, order=None, profile=None):
    """创建/编辑页的工艺参数表。已保存的值优先于方案预填。"""
    from app_process.models import AbstractExtrusionParams
    instance = _existing_process_params(order)
    if request.method == 'POST':
        return OrderProcessParamsForm(request.POST, instance=instance)
    if instance is not None:
        return OrderProcessParamsForm(instance=instance)
    initial = {}
    if profile is not None:
        for name in AbstractExtrusionParams.ALL_PARAM_FIELDS:
            initial[name] = getattr(profile, name)
    return OrderProcessParamsForm(initial=initial)


def _process_profile_picker():
    from django.urls import reverse
    from common_utils.search_picker_config import SearchPickerConfig
    return SearchPickerConfig.for_custom_url(
        modal_id='modal-process-profile',
        modal_title='选择工艺方案',
        search_url=reverse('trial_api_search'),
        display_mode='table',
        search_mode='multi',
        modal_size='lg',
        submit_on_confirm=False,
        initial_search=True,
        search_model='process_profile',
        confirm_text='确认选择',
        search_fields=[
            {'name': 'name', 'type': 'text', 'label': '方案名称', 'placeholder': '名称，支持 * 和 ?'},
            {'name': 'process_type', 'type': 'text', 'label': '工艺类型', 'placeholder': '如：双螺杆挤出'},
            {
                'name': 'material_type', 'type': 'remote-select', 'label': '适用材料类型',
                'model': 'material_type', 'api_url': reverse('common_autocomplete'),
                'value_field': 'value', 'placeholder': '选择材料类型',
            },
            {
                'name': 'machine', 'type': 'remote-select', 'label': '适用机台',
                'model': 'machinemodel', 'api_url': reverse('process_api_search'),
                'value_field': 'value', 'placeholder': '选择机台',
            },
        ],
        table_columns=[
            {'key': 'text', 'title': '方案名称'},
            {'key': 'process_type', 'title': '工艺类型', 'width': '140px'},
            {'key': 'materials', 'title': '适用材料类型'},
            {'key': 'machine', 'title': '适用机台'},
            {'key': 'screw', 'title': '螺杆组合'},
        ],
    )


def _apply_order_extras(order, cleaned):
    for name in _ORDER_EXTRA_FIELDS:
        setattr(order, name, cleaned.get(name))
    order.save(update_fields=[*_ORDER_EXTRA_FIELDS, 'updated_at'])


# ---- 共享辅助函数 ----

def _build_merged_bom(formulas, details_map=None):
    """将同实验单号下多个配方的BOM合并为多列比例展示结构。

    Returns: (rows, formula_totals, grand_total)
    """
    if not formulas:
        return [], {}, 0
    details_map = details_map or {}
    rows = []
    formula_totals = {f.pk: 0 for f in formulas}
    grand_total = 0
    # 行骨架是各版本实际领用行的并集。策略 2 只领优先级最小的一行。
    skeleton, indexes = dose_row_skeleton(formulas)
    for base_line in skeleton:
        raw_id = base_line.raw_material_id
        pct_columns = []
        row_total = 0
        for f in formulas:
            share = indexes[f.pk].get((raw_id, base_line.feeding_port))
            pct = share if share is not None else ''
            fd = details_map.get(f.pk)
            planned_qty = float(fd.planned_quantity) if fd else 0
            pct_val = float(pct) if pct else 0
            feeding_qty = round((pct_val / 100) * planned_qty, 3) if planned_qty > 0 else 0
            formula_totals[f.pk] += feeding_qty
            row_total += feeding_qty
            pct_columns.append({
                'version': f.version, 'value': pct, 'formula_pk': f.pk,
                'feeding_qty': feeding_qty if planned_qty > 0 else 0,
            })
        grand_total += row_total
        rows.append({
            'feeding_port': base_line.get_feeding_port_display(),
            'raw_material': base_line.raw_material,
            'alt_label': base_line.alt_label,
            'is_pre_mix': base_line.is_pre_mix,
            'pre_mix_order': base_line.pre_mix_order,
            'pre_mix_time': base_line.pre_mix_time,
            'weighing_scale': base_line.get_weighing_scale_display() if base_line.weighing_scale else '',
            'is_tail': base_line.is_tail,
            'pct_columns': pct_columns,
            'row_total': round(row_total, 3),
        })
    formula_totals = {k: round(v, 3) for k, v in formula_totals.items()}
    return rows, formula_totals, round(grand_total, 3)


def _build_bom_data(formulas):
    """构建供前端JS动态计算配料表的Python字典（由模板 json_script 序列化）。

    与 _build_merged_bom() 使用同一行骨架，行下标必须对齐。
    输出只保留各版本比例，避免把 HTML 渲染字段塞进 JS。
    """
    if not formulas:
        return {'formulas': [], 'rows': []}
    rows = []
    skeleton, indexes = dose_row_skeleton(formulas)
    for base_line in skeleton:
        raw_id = base_line.raw_material_id
        percentages = {}
        for f in formulas:
            share = indexes[f.pk].get((raw_id, base_line.feeding_port))
            percentages[str(f.pk)] = float(share) if share is not None else 0
        rows.append({'percentages': percentages})
    return {
        'formulas': [{'pk': str(f.pk), 'version': f.version} for f in formulas],
        'rows': rows,
    }


def _build_grouped_test_items():
    """构建测试项目分组数据"""
    return group_test_configs()


def _test_packages():
    """工单页预选组合包按钮。prefetch 测试项，避免按钮逐个查 id。"""
    return TestConfigPackage.objects.select_related('creator').prefetch_related('test_configs').order_by('name')


def _mold_packages():
    """工单页注塑组合包。数据按包 id 给出模具和数量，供按钮填表。"""
    packages = list(
        MoldRequirementPackage.objects.select_related('creator').prefetch_related('items').order_by('name')
    )
    data = {
        str(package.pk): [
            {'mold_id': item.mold_id, 'quantity': item.quantity}
            for item in package.items.all()
        ]
        for package in packages
    }
    return packages, data


def _save_mold_matrix(order, formset, formula_pks):
    """批量保存模具矩阵：delete-all-then-recreate。

    一行 formset form = 一个模具，变体列数据从 formset.get_variant_qtys() 读取。
    """
    order.mold_requirements.filter(injection_task__isnull=True).delete()
    for i, form in enumerate(formset):
        if form.cleaned_data.get('DELETE'):
            continue
        mold = form.cleaned_data.get('mold')
        if not mold:
            continue
        variant_qtys = formset.get_variant_qtys(i)
        if not variant_qtys:
            continue
        mr = MoldRequirement.objects.create(
            production_order=order, mold=mold, order=i,
        )
        for formula_pk, qty in variant_qtys.items():
            MoldRequirementFormulaDetail.objects.create(
                mold_requirement=mr,
                formula_id=formula_pk,
                specimen_quantity=qty,
            )


def _build_mold_formset_initial(order, formulas):
    """从现有 DB 数据构建 formset 初始值（纯函数，无副作用）。

    Returns:
        (queryset, variant_qty_map)
        queryset — 每个模具一行 MoldRequirement，供 formset queryset 参数
        variant_qty_map — {form_index: {formula_pk: quantity, ...}}，供模板回填变体列值
    """
    existing = list(order.mold_requirements.filter(
        injection_task__isnull=True,
    ).prefetch_related('formula_details').order_by('order', 'pk'))

    instances = []
    variant_qty_map = {}
    for i, mr in enumerate(existing):
        instances.append(mr)
        variant_qty_map[i] = {
            str(detail.formula_id): detail.specimen_quantity
            for detail in mr.formula_details.all()
        }
    queryset = MoldRequirement.objects.filter(
        pk__in=[i.pk for i in instances]
    ) if instances else MoldRequirement.objects.none()
    return queryset, variant_qty_map


def _resolve_planned_quantity(post_data, formula_id, fallback=0):
    """解析某个配方版本的「计划产量」提交值 —— 创建页与编辑页共用同一条规则。

    不能空串 → 0；解析失败 → fallback。
    创建页没有旧值可保留，fallback 用默认的 0；编辑页传库里的当前值，
    因为原实现对 ValueError 是 pass（即保留旧值），不是置 0。

    抽到模块级是为了让「计划产量合计是否为 0」的校验与真正写进去的值
    不可能漂移 —— 两处各写一份解析是这类校验最容易出的错。
    """
    raw = post_data.get(f'planned_qty_{formula_id}', '')
    if not raw:
        return 0
    try:
        return float(raw)
    except (ValueError, TypeError):
        return fallback


@dataclass(frozen=True)
class _PostedFormulaDetail:
    """校验失败重渲染时用来回显用户输入的精简对象。

    只暴露模板与 _build_merged_bom 实际读取的两个属性，避免去动数据库实例。
    """
    planned_quantity: float
    needs_color_matching: bool


def _posted_formula_details_map(post_data, formulas, stored_details=None):
    """构建回显用的 formula_details_map —— 以 POST 里用户刚填的值为准。

    计划产量/配色标记的输入框取值来自 formula_details_map。若这里不回显 POST，
    用户一被校验拦下就会看到自己填的内容被重置：编辑页退回库里的旧值，
    创建页更糟 —— 它的 map 在没有工单时恒为空，于是全部返回 0。

    Args:
        stored_details: {formula_pk: ProductionOrderFormulaDetail}，编辑页传库里的
            记录，解析失败时回落到它的现值（与写入规则一致）；创建页无旧值可不传。
    """
    stored_details = stored_details or {}
    result = {}
    for f in formulas:
        stored = stored_details.get(f.pk)
        result[f.pk] = _PostedFormulaDetail(
            planned_quantity=_resolve_planned_quantity(
                post_data, f.pk, stored.planned_quantity if stored else 0),
            needs_color_matching=post_data.get(f'needs_color_{f.pk}') == 'on',
        )
    return result


def _build_variant_qty_map_from_post(post_data, formula_pks):
    """从 POST 数据提取变体列值，构建 {row_idx: {formula_pk_str: qty}} 映射。

    用于 POST 验证失败后回填变体列输入框，避免用户数据丢失。
    """
    total = int(post_data.get('mold-TOTAL_FORMS', 0))
    variant_qty_map = {}
    for i in range(total):
        for pk in formula_pks:
            key = f'variant_qty_{i}_{pk}'
            val = post_data.get(key, '')
            if val:
                try:
                    qty = int(val)
                except (ValueError, TypeError):
                    qty = 0
                if qty != 0:
                    variant_qty_map.setdefault(i, {})[str(pk)] = qty
    return variant_qty_map


def _build_form_error_message(form, heading='保存失败，请修正以下问题：'):
    """把一份表单的字段错误收成一条多行 message。

    第一行是标题，toast 会把它当加粗标题，其余行当明细。
    ``__all__`` 没有字段标签，只写错误本身。
    """
    lines = [heading]
    for field_name, errs in form.errors.items():
        if field_name == '__all__' or field_name not in form.fields:
            label = ''
        else:
            label = form[field_name].label
        for e in errs:
            lines.append(f'• {label}: {e}' if label else f'• {e}')
    return '\n'.join(lines)


def _build_mold_formset_error_message(formset):
    """构建 formset 验证错误信息（纯文本，多行用 \\n 分隔）"""
    lines = ['模具需求保存失败，请修正以下问题：']
    for e in formset.non_form_errors():
        lines.append(f'• {e}')
    for i, sf in enumerate(formset):
        if not sf.errors:
            continue
        for field_name, errs in sf.errors.items():
            label = sf[field_name].label if field_name in sf.fields else field_name
            for e in errs:
                lines.append(f'• 第{i+1}行 {label}: {e}')
    return '\n'.join(lines) if len(lines) > 1 else ''


# ---- 视图 ----

class ProductionOrderDetailView(TrialOrderViewAccessMixin, DetailView):
    """排产工单详情 — 工单管理权限"""
    permission_required = 'app_trial_production.view_productionorder'
    model = ProductionOrder
    template_name = 'apps/app_trial_production/order/detail.html'
    context_object_name = 'order'

    def get_object(self, queryset=None):
        return self.get_object_or_deny()

    def get_queryset(self):
        qs = super().get_queryset()
        if qs is None:
            qs = self.model.objects.all()
        return qs.select_related(
            'project__material', 'project_node',
            'research_project', 'research_node',
            'process_profile',
            'creator', 'production_base', 'extruder_operator', 'workflow_instance',
        ).prefetch_related(
            'formula_details__formula',
            'process_profile__machine_links__machine',
            'process_profile__machine_links__screw_combinations',
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        order = self.object

        # 子任务状态
        ext = getattr(order, 'extrusion_task', None)
        color = getattr(order, 'color_task', None)
        injection = getattr(order, 'injection_task', None)
        context['extrusion_task'] = ext
        context['color_task'] = color
        context['injection_task'] = injection
        from django.core.exceptions import ObjectDoesNotExist
        try:
            context['process_params'] = order.process_params
        except ObjectDoesNotExist:
            context['process_params'] = None

        # 测试任务
        testing_tasks = order.testing_tasks.all()
        context['testing_tasks'] = testing_tasks
        detail_test_items = list(
            order.test_items.select_related('category').order_by('category__order', 'order', 'name')
        )
        context['detail_test_items'] = detail_test_items
        context['tests_pending'] = bool(detail_test_items) and not testing_tasks.exists()

        # 配色任务跳转定位参数：首个需配色且能定位的配方
        context['color_formula_redirect'] = ''
        for fd in order.formula_details.filter(needs_color_matching=True):
            f = LabFormula.objects.filter(pk=fd.formula_id).select_related(
                'project_node', 'research_node').first()
            if f and f.project_node_id:
                context['color_formula_redirect'] = (
                    f'stage={f.project_node.stage}'
                    f'&round={f.project_node.round}'
                    f'&formula_id={f.pk}'
                )
                break
            if f and f.research_node_id:
                context['color_formula_redirect'] = (
                    f'stage={f.research_node.stage_id}'
                    f'&round={f.research_node.round}'
                    f'&formula_id={f.pk}'
                )
                break

        # 配方信息
        formulas = list(LabFormula.objects.filter(
            code=order.trial_code,
            **_formula_project_lookup(order.research_project_id, order.project_id),
        ).select_related(
            'material_type', 'process',
        ).prefetch_related(
            'bom_lines__raw_material__category',
            'color_powder_bom__entries__raw_material',
            'process__machine_links__machine',
            'process__machine_links__screw_combinations',
        ).order_by('version'))

        context['formulas'] = formulas
        details_map = {fd.formula_id: fd for fd in order.formula_details.all()}
        context['formula_pairs'] = [(f, details_map.get(f.pk)) for f in formulas]
        context['formula_details'] = list(order.formula_details.all())
        context['has_any_color_matching'] = any(
            fd.needs_color_matching for fd in details_map.values())

        # BOM 合并展示
        context['merged_bom_rows'], formula_totals_map, context['bom_grand_total'] = \
            _build_merged_bom(formulas, details_map)
        context['bom_formula_columns'] = [
            {
                'version': f.version,
                'pk': f.pk,
                'planned_qty': details_map.get(f.pk).planned_quantity if details_map.get(f.pk) else 0,
                'total': formula_totals_map.get(f.pk, 0),
                'needs_color': details_map.get(f.pk).needs_color_matching if details_map.get(f.pk) else False,
            }
            for f, _ in context['formula_pairs']
        ]

        # 模具需求矩阵
        if injection:
            context['mold_matrix'] = self._build_mold_matrix(
                injection.mold_requirements.prefetch_related('formula_details'), formulas)
        else:
            plans = order.mold_requirements.filter(
                injection_task__isnull=True,
            ).select_related('mold').prefetch_related('formula_details')
            if plans.exists():
                context['mold_matrix'] = self._build_mold_matrix(
                    plans, formulas, is_pending=True)


        # 操作权限：复用 ExtrusionTaskAccessMixin 的动态角色配置
        context['can_start_extrusion'] = order.can_start_extrusion and \
            ExtrusionTaskAccessMixin.user_has_access(self.request.user)

        return context

    @staticmethod
    def _build_mold_matrix(mold_requirements, formulas, is_pending=False):
        """构建模具×配方矩阵（详情页展示用）"""
        mold_map = {}
        for mr in mold_requirements:
            mold = mr.mold
            if mold.pk not in mold_map:
                mold_map[mold.pk] = {'mold': mold, 'quantities': {}, 'cells': []}
            for detail in mr.formula_details.all():
                mold_map[mold.pk]['quantities'][detail.formula_id] = detail.specimen_quantity
        mold_rows = list(mold_map.values())
        for row in mold_rows:
            row_total = 0
            for f in formulas:
                qty = row['quantities'].get(f.pk, 0)
                row['cells'].append({'formula_pk': f.pk, 'qty': qty})
                row_total += qty
            row['row_total'] = row_total
        formula_totals = []
        grand_total = 0
        for f in formulas:
            total = sum(row['quantities'].get(f.pk, 0) for row in mold_rows)
            formula_totals.append({'formula_pk': f.pk, 'total': total})
            grand_total += total
        result = {
            'mold_rows': mold_rows,
            'formulas': formulas,
            'formula_totals': formula_totals,
            'grand_total': grand_total,
        }
        if is_pending:
            result['is_pending'] = True
        return result

class ProductionOrderCreateView(TrialOrderWriteAccessMixin, CreateView):
    """创建排产工单"""
    permission_required = 'app_trial_production.add_productionorder'
    model = ProductionOrder
    form_class = ProductionOrderForm
    template_name = 'apps/app_trial_production/order/form.html'

    def get_initial(self):
        initial = super().get_initial()
        initial['quantity_planned'] = 0  # 默认值，JS 会根据计划产量动态更新
        initiate_data = self.request.session.get('trial_initiate_data')
        if initiate_data:
            initial['process_profile'] = initiate_data.get('process_profile_id')
            initial['sap_material_code'] = initiate_data.get('sap_material_code', '')
        return initial

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['page_mode'] = 'create'
        context['formula_details_map'] = {}
        context['existing_test_item_ids'] = set()
        context['mold_types'] = MoldType.objects.filter(status='AVAILABLE').order_by('mold_code')
        initiate_data = self.request.session.get('trial_initiate_data')
        if initiate_data:
            context['initiate_data'] = initiate_data
            context['trial_code'] = initiate_data.get('trial_code', '')
            formulas = list(LabFormula.objects.filter(
                code=initiate_data.get('trial_code', ''),
                **_formula_project_lookup(
                    _coerce_pk(initiate_data.get('research_project_id')),
                    _coerce_pk(initiate_data.get('project_id')),
                ),
            ).prefetch_related('bom_lines__raw_material__category').order_by('version'))
            context['trial_formulas'] = formulas
            context['formula_process_url'] = formula_process_url(formulas[0]) if formulas else ''

            # BOM 合并展示 + JS 计算数据
            context['merged_bom_rows'] = _build_merged_bom(formulas)[0]
            context['bom_data'] = _build_bom_data(formulas)

            # 构建模具 formset（一行=一个模具，变体列由模板裸 <input> 渲染）
            formula_pks = [f.pk for f in formulas]
            test_molds = MoldType.objects.filter(
                status='AVAILABLE', mold_type='TEST_SPECIMEN',
            ).order_by('mold_code')

            if self.request.method == 'POST':
                context['mold_formset'] = MoldRequirementRowFormSet(
                    self.request.POST, prefix='mold', formula_pks=formula_pks)
                # 从 POST 数据恢复变体列值（验证失败时保留用户输入）
                context['variant_qty_map'] = _build_variant_qty_map_from_post(
                    self.request.POST, formula_pks,
                )
                # 同理恢复计划产量与配色标记 —— 本页原先只在没有工单时给空 map，
                # 不做这一步的话用户填的产量会被全部重置为 0
                context['formula_details_map'] = _posted_formula_details_map(
                    self.request.POST, formulas)
            else:
                initial = [{'mold': m} for m in test_molds]
                # Django modelformset 的 initial 分配给 extra 表单，
                # 因此 extra 必须 ≥ len(initial) 才能让预填行显示。
                from app_trial_production.forms import (
                    BaseMoldRequirementRowFormSet, MoldRequirementRowForm,
                )
                PrefillFormSet = modelformset_factory(
                    MoldRequirement,
                    form=MoldRequirementRowForm,
                    formset=BaseMoldRequirementRowFormSet,
                    extra=len(initial),
                    can_delete=True,
                )
                context['mold_formset'] = PrefillFormSet(
                    queryset=MoldRequirement.objects.none(),
                    initial=initial, prefix='mold', formula_pks=formula_pks,
                )
                context['variant_qty_map'] = {}
            context['formula_pks'] = formula_pks

        # 测试项目分组
        context['grouped_test_items'] = _build_grouped_test_items()
        context['test_packages'] = _test_packages()
        context['mold_packages'], context['mold_package_data'] = _mold_packages()
        context['params_form'] = _build_params_form(
            self.request,
            profile=getattr(context.get('form'), 'selected_profile', None),
        )
        context['search_picker'] = _process_profile_picker()
        return context

    def form_invalid(self, form, *, already_messaged=False):
        """主表单自身校验失败时给出字段级提示，否则页面静默弹回。

        模具、计划产量、工艺参数在调用前已经发过自己的 message，
        这时不能再把主表单的错误叠上去。
        """
        if not already_messaged:
            messages.error(self.request, _build_form_error_message(form))
        return super().form_invalid(form)

    def form_valid(self, form):
        initiate_data = self.request.session.get('trial_initiate_data') or {}
        post = self.request.POST
        trial_code = post.get('trial_code') or initiate_data.get('trial_code', '')
        project_id = _posted_or_session_pk(post, initiate_data, 'project_id')
        project_node_id = _posted_or_session_pk(post, initiate_data, 'project_node_id')
        research_project_id = _posted_or_session_pk(post, initiate_data, 'research_project_id')
        research_node_id = _posted_or_session_pk(post, initiate_data, 'research_node_id')

        if project_id:
            from app_project.models import Project
            project = get_object_or_404(Project, pk=project_id)
            # 业务校验（非权限覆写）：只有项目负责人或协同成员能给该项目发起排产。
            # 不能走 self.check_object_permission(project) —— 本 mixin 的
            # user_link_fields=['creator'] 对 Project 探测不到 owner，
            # owner 模式下会 fail-closed 拒绝所有新建。
            TrialProductionAccessMixin.check_project_ownership(project, self.request.user)
        if research_project_id:
            from app_basic_research.models import ResearchProject
            from app_basic_research.mixins import BasicResearchAccessMixin
            research = get_object_or_404(ResearchProject, pk=research_project_id)
            checker = BasicResearchAccessMixin()
            checker.request = self.request
            checker.check_edit_permission(research)

        # 构建配方明细
        formulas = list(LabFormula.objects.filter(
            code=trial_code,
            **_formula_project_lookup(research_project_id, project_id),
        ).order_by('version'))

        formula_details = []
        for f in formulas:
            formula_details.append({
                'formula_id': f.pk,
                'planned_quantity': _resolve_planned_quantity(self.request.POST, f.pk),
                'needs_color_matching': self.request.POST.get(f'needs_color_{f.pk}') == 'on',
            })

        # 测试项目
        test_item_ids = self.request.POST.getlist('test_items') or None

        # ★ 先校验模具 formset（仅读 POST 数据，无需事务），失败则直接返回表单
        mold_formset = MoldRequirementRowFormSet(
            self.request.POST, prefix='mold',
            formula_pks=[f['formula_id'] for f in formula_details],
        )
        if not mold_formset.is_valid():
            error_msg = _build_mold_formset_error_message(mold_formset)
            messages.error(self.request, error_msg)
            return self.form_invalid(form, already_messaged=True)

        # ★ 计划产量合计必须大于 0
        # 与编辑页同一条规则：全为 0（或全部留空）的工单没有排产意义 ——
        # 下游按 planned_quantity 摊投料量，全 0 会让 BOM 投料量整片变成 0。
        if sum(fd['planned_quantity'] for fd in formula_details) <= 0:
            messages.error(
                self.request,
                '计划产量合计必须大于 0 —— 请至少为一个配方版本填写计划产量。')
            return self.form_invalid(form, already_messaged=True)

        params_form = _build_params_form(self.request)
        if not params_form.is_valid():
            messages.error(
                self.request,
                _build_form_error_message(params_form, '工艺参数有误，请修正以下问题：'))
            return self.form_invalid(form, already_messaged=True)

        with transaction.atomic():
            # 委托 Service 创建工单
            self.object = ProductionOrderService.create_order(
                user=self.request.user,
                trial_code=trial_code,
                project_id=project_id,
                project_node_id=project_node_id,
                research_project_id=research_project_id,
                research_node_id=research_node_id,
                process_profile_id=form.instance.process_profile_id,
                formula_details=formula_details,
                test_item_ids=test_item_ids,
                sap_material_code=form.cleaned_data.get('sap_material_code', ''),
                packaging_desc=form.cleaned_data.get('packaging_desc', ''),
                storage_location=form.cleaned_data.get('storage_location', ''),
                remark=form.cleaned_data.get('remark', ''),
            )

            _apply_order_extras(self.object, form.cleaned_data)
            params_form.instance.production_order = self.object
            params_form.save()

            # 保存模具矩阵
            _save_mold_matrix(
                self.object, mold_formset,
                [f['formula_id'] for f in formula_details],
            )

        self.request.session.pop('trial_initiate_data', None)
        messages.success(self.request, f'生产工单 {self.object.code} 创建成功')
        return redirect('trial_order_detail', pk=self.object.pk)


class ProductionOrderUpdateView(TrialOrderWriteAccessMixin, UpdateView):
    """编辑排产工单（仅草稿状态可编辑）"""
    permission_required = 'app_trial_production.change_productionorder'
    model = ProductionOrder
    form_class = ProductionOrderUpdateForm
    template_name = 'apps/app_trial_production/order/form.html'

    def get_object(self, queryset=None):
        obj = get_object_or_404(ProductionOrder, pk=self.kwargs['pk'])
        if obj.status != ProductionOrder.Status.DRAFT:
            raise PermissionDenied('仅草稿状态的工单可编辑')
        # 走 mixin 统一裁决：有项目查项目归属，无项目查创建人（门控关闭时整体放行）。
        # check_edit_permission 内部已前置 check_object_permission，
        # 这里保留显式调用是为了让「业务状态校验 → 可见性」顺序更清楚。
        self.check_object_permission(obj)
        self.check_edit_permission(obj)      # 打开编辑页也要编辑权
        return obj

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        order = self.object
        context['page_mode'] = 'edit'

        context['mold_types'] = MoldType.objects.filter(status='AVAILABLE').order_by('mold_code')

        # 配方信息（从订单的 trial_code + project 查找）
        formulas = list(LabFormula.objects.filter(
            code=order.trial_code,
            **_formula_project_lookup(order.research_project_id, order.project_id),
        ).prefetch_related('bom_lines__raw_material__category').order_by('version'))
        context['trial_formulas'] = formulas

        # 现有配方明细 → 预填计划产量 & 配色标记
        stored_details_map = {}
        for fd in order.formula_details.all():
            stored_details_map[fd.formula_id] = fd

        # POST 回显：校验失败重渲染时用用户刚填的值，否则会被库里的旧值覆盖
        if self.request.method == 'POST':
            formula_details_map = _posted_formula_details_map(
                self.request.POST, formulas, stored_details_map)
        else:
            formula_details_map = stored_details_map
        context['formula_details_map'] = formula_details_map

        # BOM 合并展示 + JS 计算数据
        context['merged_bom_rows'] = _build_merged_bom(formulas, formula_details_map)[0]
        context['bom_data'] = _build_bom_data(formulas)

        # 现有模具配置（从 mold_requirements 读取，构建 formset 初始值）
        formula_pks = [f.pk for f in formulas]
        context['formula_pks'] = formula_pks

        if self.request.method == 'POST':
            context['mold_formset'] = MoldRequirementRowFormSet(
                self.request.POST, prefix='mold', formula_pks=formula_pks)
            context['variant_qty_map'] = _build_variant_qty_map_from_post(
                self.request.POST, formula_pks,
            )
        else:
            queryset, variant_qty_map = _build_mold_formset_initial(order, formulas)
            context['mold_formset'] = MoldRequirementRowFormSet(
                queryset=queryset, prefix='mold', formula_pks=formula_pks)
            context['variant_qty_map'] = variant_qty_map

        # 已选测试项目 ID 集合
        context['existing_test_item_ids'] = set(
            order.test_items.values_list('pk', flat=True)
        )

        # 测试项目分组
        context['grouped_test_items'] = _build_grouped_test_items()
        context['test_packages'] = _test_packages()
        context['mold_packages'], context['mold_package_data'] = _mold_packages()
        context['params_form'] = _build_params_form(
            self.request,
            order=self.object,
            profile=getattr(context.get('form'), 'selected_profile', None),
        )
        context['search_picker'] = _process_profile_picker()

        return context

    def form_invalid(self, form, *, already_messaged=False):
        """主表单自身校验失败时给出字段级提示，否则页面静默弹回。"""
        if not already_messaged:
            messages.error(self.request, _build_form_error_message(form))
        return super().form_invalid(form)

    def form_valid(self, form):
        # ★ 先校验模具 formset（仅读 POST 数据），失败则直接返回表单
        formula_pks = [fd.formula_id for fd in self.object.formula_details.all()]
        mold_formset = MoldRequirementRowFormSet(
            self.request.POST, prefix='mold', formula_pks=formula_pks)
        if not mold_formset.is_valid():
            error_msg = _build_mold_formset_error_message(mold_formset)
            messages.error(self.request, error_msg)
            return self.form_invalid(form, already_messaged=True)

        # ★ 计划产量合计必须大于 0
        # 全为 0（或全部留空）的工单没有排产意义：下游按 planned_quantity 摊投料量，
        # 计划产量全 0 会让 BOM 投料量整片变成 0，挤出、注塑都拿不到有效数据。
        planned_total = sum(
            float(_resolve_planned_quantity(
                self.request.POST, fd.formula_id, fd.planned_quantity) or 0)
            for fd in self.object.formula_details.all()
        )
        if planned_total <= 0:
            messages.error(
                self.request,
                '计划产量合计必须大于 0 —— 请至少为一个配方版本填写计划产量。')
            return self.form_invalid(form, already_messaged=True)

        params_form = _build_params_form(self.request, order=self.object)
        if not params_form.is_valid():
            messages.error(
                self.request,
                _build_form_error_message(params_form, '工艺参数有误，请修正以下问题：'))
            return self.form_invalid(form, already_messaged=True)

        with transaction.atomic():
            order = form.save()
            params_form.instance.production_order = order
            params_form.save()

            # 更新配方明细 & 计划总产量
            total_qty = 0
            for fd in order.formula_details.all():
                # 解析失败保留库里的旧值（fallback 传当前值），不是置 0
                fd.planned_quantity = _resolve_planned_quantity(
                    self.request.POST, fd.formula_id, fd.planned_quantity)
                fd.needs_color_matching = self.request.POST.get(
                    f'needs_color_{fd.formula_id}') == 'on'
                fd.save(update_fields=['planned_quantity', 'needs_color_matching'])
                total_qty += float(fd.planned_quantity or 0)

            # 保存模具矩阵（delete-all-then-recreate）
            _save_mold_matrix(order, mold_formset, formula_pks)

            # 更新测试项目
            test_item_ids = self.request.POST.getlist('test_items')
            if test_item_ids:
                order.test_items.set([int(tid) for tid in test_item_ids if tid.isdigit()])
            else:
                order.test_items.clear()

            order.quantity_planned = total_qty
            order.save(update_fields=['quantity_planned', 'updated_at'])

            logger.info(
                f"ProductionOrder {order.code} updated by {self.request.user}, "
                f"mold_plan_count={order.mold_requirements.filter(injection_task__isnull=True).count()}, "
                f"formula_count={order.formula_details.count()}, test_items={len(test_item_ids)}"
            )
        messages.success(self.request, '工单更新成功')
        return redirect('trial_order_detail', pk=order.pk)


class ProductionOrderStartWorkflowView(TrialOrderWriteAccessMixin, View):
    """DRAFT → 发起审批流程（仅研发人员）"""
    permission_required = 'app_trial_production.change_productionorder'

    def post(self, request, pk):
        order = get_object_or_404(ProductionOrder, pk=pk)
        if not order.can_start_workflow:
            messages.warning(request, '当前状态不可发起审批')
            return redirect('trial_order_detail', pk=order.pk)

        if order.project:
            # 走 mixin 统一裁决：有项目查项目归属，无项目查创建人（门控关闭时整体放行）。
            self.check_object_permission(order)
            self.check_edit_permission(order)   # 写路径补编辑权
        elif order.creator_id != request.user.pk:
            raise PermissionDenied("您不是该工单的创建者")

        config = TrialProductionConfig.get()
        if not config.workflow_definition:
            messages.error(request, '未配置审批流程，请先在排产配置中设置')
            return redirect('trial_order_detail', pk=order.pk)

        try:
            ProductionOrderService.start_workflow(order, config.workflow_definition, request.user)
            messages.success(request, '审批流程已启动')
        except InvalidStateTransition as e:
            logger.exception(f"Workflow start failed for order {order.code}")
            messages.error(request, f'启动审批流程失败：{e}')
        return redirect('trial_order_detail', pk=order.pk)


class ProductionOrderInitiateView(TrialOrderWriteAccessMixin, View):
    """从配方过程页点击'试验排产'按钮"""
    permission_required = 'app_trial_production.add_productionorder'

    def post(self, request):
        trial_code = request.POST.get('trial_code')
        project_id = request.POST.get('project_id')
        project_node_id = request.POST.get('project_node_id')

        research_project_id = request.POST.get('research_project_id')
        research_node_id = request.POST.get('research_node_id')
        if research_project_id and project_id:
            messages.error(request, '不能同时关联商业项目和基础研究项目')
            return redirect(request.META.get('HTTP_REFERER', '/'))

        if project_id:
            from app_project.models import Project
            project = get_object_or_404(Project, pk=project_id)
            # 业务校验（非权限覆写）：同上，走静态方法而非 check_object_permission
            TrialProductionAccessMixin.check_project_ownership(project, request.user)
        if research_project_id:
            from app_basic_research.models import ResearchProject
            from app_basic_research.mixins import BasicResearchAccessMixin
            research = get_object_or_404(ResearchProject, pk=research_project_id)
            checker = BasicResearchAccessMixin()
            checker.request = request
            checker.check_edit_permission(research)

        formulas = LabFormula.objects.filter(
            code=trial_code,
            **({'research_project_id': research_project_id} if research_project_id
               else {'project_id': project_id}),
        ).order_by('version')

        if not formulas.exists():
            messages.error(request, f'未找到实验单号 {trial_code} 的配方')
            return redirect(request.META.get('HTTP_REFERER', '/'))

        first = formulas.first()
        project_name = first.project.name if first.project else (
            first.research_project.name if first.research_project_id else ''
        )

        # 沿 配方→项目→成品材料 链查找 SAP 物料编码
        sap_material_code = ''
        if first.project and first.project.material:
            sap_material_code = first.project.material.sap_material_code or ''

        request.session['trial_initiate_data'] = {
            'trial_code': trial_code,
            'project_id': int(project_id) if project_id else None,
            'project_node_id': int(project_node_id) if project_node_id else None,
            'research_project_id': int(research_project_id) if research_project_id else None,
            'research_node_id': int(research_node_id) if research_node_id else None,
            'project_name': project_name,
            'formula_name': first.name,
            'process_profile_id': first.process_id,
            'material_type_id': first.material_type_id,
            'sap_material_code': sap_material_code,
        }
        return redirect('trial_order_create')


class ProductionOrderDeleteView(TrialOrderWriteAccessMixin, View):
    """删除草稿工单 — 研发发起人权限，且仅创建人或超级用户可操作"""
    permission_required = 'app_trial_production.delete_productionorder'

    def post(self, request, pk):
        order = get_object_or_404(ProductionOrder, pk=pk)

        if order.status != ProductionOrder.Status.DRAFT:
            messages.error(request, '只有草稿状态的工单才能删除')
            return redirect('trial_order_detail', pk=order.pk)

        if not (request.user.is_superuser or order.creator_id == request.user.pk):
            raise PermissionDenied('您不是该工单的创建者，无权删除')

        order_code = order.code
        ProductionOrderService.delete_draft(order)
        messages.success(request, f'草稿工单 {order_code} 已删除')
        return redirect('trial_dashboard')


class ProductionOrderPrintView(TrialOrderViewAccessMixin, DetailView):
    """排产工单打印 — 工单管理权限，输出 A4 HTML 打印页面"""
    permission_required = 'app_trial_production.view_productionorder'
    model = ProductionOrder
    template_name = 'apps/app_trial_production/order/print_sheet.html'
    context_object_name = 'order'

    def get_object(self, queryset=None):
        return self.get_object_or_deny()

    def get_queryset(self):
        qs = super().get_queryset()
        if qs is None:
            qs = self.model.objects.all()
        return qs.select_related(
            'project__material__category',
            'project__repository__customer',
            'project_node',
            'process_profile',
            'process_params',
            'creator', 'production_base', 'extruder_operator',
        ).prefetch_related(
            'formula_details__formula',
            'mold_requirements__mold',
            'mold_requirements__formula_details',
            'process_profile__machine_links__machine',
            'process_profile__machine_links__screw_combinations',
        )

    def get(self, request, *args, **kwargs):
        self.object = self.get_object()
        from app_trial_production.printing.renderer import (
            TrialProductionSheetRenderer,
        )
        renderer = TrialProductionSheetRenderer(production_order=self.object)
        return HttpResponse(renderer.render_html())


class ProductionOrderStartExtrusionView(ExtrusionTaskAccessMixin, View):
    """开始挤出 — 创建 ExtrusionTask + ColorMatchingTask，跳转挤出详情（仅挤出操作员）"""
    permission_required = 'app_trial_production.change_extrusiontask'

    def post(self, request, pk):
        order = get_object_or_404(ProductionOrder, pk=pk, status='ACCEPTED')
        self.check_object_permission(order)
        self.check_edit_permission(order)     # 写路径补编辑权
        try:
            ProductionOrderService.start_extrusion(order, request.user)
            messages.success(request, f'工单 {order.code} 已开始挤出生产')
        except InvalidStateTransition as e:
            logger.exception(f"Failed to start extrusion for order {order.pk}")
            messages.error(request, f'开始挤出失败：{e}')
        return redirect('trial_order_detail', pk=pk)
