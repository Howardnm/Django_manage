"""
Django 管理命令: 从 SAP 同步 A01*/A03*/1001*/1002* 原材料到 app_raw_material。

用法:
    python manage.py sync_raw_materials                        # 全量同步
    python manage.py sync_raw_materials --dry-run              # 仅预览，不写入
    python manage.py sync_raw_materials --limit 100            # 每段限制条数
    python manage.py sync_raw_materials --order-by MATNR        # 按编号排序同步

实现说明:
    每个料号段（SYNC_PATTERNS）单独发一次 RFC，服务端按前缀筛选后在 Polars
    端合并。不要图省事改成单次 A0* 宽拉——那会让 1001*/1002* 段永远拿不到数据，
    还得多拉几千条再在客户端丢掉。

定时调度 (Windows Task Scheduler):
    触发器: 每小时 / 每天
    操作:   启动程序 python.exe
    参数:   manage.py sync_raw_materials
    起始于: 项目根目录
"""

import polars as pl

from django.core.management.base import BaseCommand
from django.db import transaction

from app_sap_services import sap, sap_health_check
from app_sap_services.definitions.material import MaterialQuery
from app_raw_material.models import Plant, RawMaterial, RawMaterialType


DEFAULT_CATEGORY_NAME = "未分类"
CHUNK_SIZE = 500

# 同步的物料编号匹配模式，每段单独下发到 SAP 服务端筛选
SYNC_PATTERNS = ("A01*", "A03*", "1001*", "1002*", "K09015*")


class Command(BaseCommand):
    help = "从 SAP 同步 A01*/A03*/1001*/1002* 原材料到本地 RawMaterial 表"

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run", action="store_true",
            help="仅查询并预览，不写入数据库",
        )
        parser.add_argument(
            "--limit", type=int, default=0,
            help="每个料号段各自的条数上限（0 = 不限制）",
        )
        parser.add_argument(
            "--order-by", type=str, default="MATNR",
            help="排序字段，多个用逗号分隔，-前缀降序（默认: MATNR）",
        )

    def handle(self, *args, **options):
        dry_run = options["dry_run"]
        limit = options["limit"]
        order_by = options["order_by"]

        self.stdout.write(
            self.style.MIGRATE_HEADING(
                f"\n=== 开始 SAP 原材料同步 "
                f"({', '.join(SYNC_PATTERNS)})... ==="
            )
        )
        if dry_run:
            self.stdout.write(
                self.style.WARNING("   [DRY-RUN] 预览模式，不会写入数据库")
            )

        # ── 1. 健康检查 ──
        health = sap_health_check()
        if health.get("status") != "healthy":
            self.stdout.write(
                self.style.ERROR(
                    f"   [ERR] SAP 连接失败: {health.get('error', '未知错误')}"
                )
            )
            return
        self.stdout.write(
            f"   [OK] SAP 连接正常 "
            f"(ashost={health.get('ashost')}, client={health.get('client')})"
        )

        # ── 2. 默认分类 ──
        default_category, _ = RawMaterialType.objects.get_or_create(
            name=DEFAULT_CATEGORY_NAME,
            defaults={
                "code": "UNKNOWN", "order": 999,
                "description": "SAP 同步时自动创建的默认分类",
            },
        )

        # ── 3. SAP 逐段查询（每段一次 RFC，Polars 端合并）──
        # RfcQuery.filter 内部是 dict.update，同名 kwarg 互相覆盖，
        # 无法在一次调用里表达"A01* 或 1001*"这种 OR，故按段拆开调用。
        chunks = []
        failed = 0
        for pattern in SYNC_PATTERNS:
            try:
                query = sap.rfc(MaterialQuery).filter(mat_range__cp=pattern)
                if order_by:
                    query = query.order_by(
                        *[f.strip() for f in order_by.split(",")]
                    )
                if limit and limit > 0:
                    query = query.limit(limit)
                part = query.collect()
            except Exception as e:
                failed += 1
                self.stdout.write(
                    self.style.ERROR(f"   [{pattern}] SAP 查询失败: {e}")
                )
                continue

            self.stdout.write(f"   [{pattern}] SAP 返回: {part.height} 条")
            if not part.is_empty():
                chunks.append(part)

        if failed == len(SYNC_PATTERNS):
            self.stdout.write(
                self.style.ERROR("   所有料号段的 SAP 查询均失败，同步终止")
            )
            return

        if not chunks:
            self.stdout.write(self.style.WARNING("   没有符合条件的数据，同步结束"))
            return

        df = pl.concat(chunks)
        self.stdout.write(
            f"   合并 {len(chunks)}/{len(SYNC_PATTERNS)} 个料号段: {df.height} 条"
        )

        # ── 4. 同步 ──
        if dry_run:
            self._dry_run(df, default_category)
        else:
            self._live_sync(df, default_category)

    # ------------------------------------------------------------------
    # dry-run
    # ------------------------------------------------------------------

    def _dry_run(self, df: pl.DataFrame, default_category):
        will_create = 0
        will_update = 0
        will_skip = 0

        # 预加载 物料编码 -> (当前分类ID, 当前名称), 用于跳过已清洗记录并展示当前名称
        rm_map = {
            rm.warehouse_code: (rm.category_id, rm.name)
            for rm in RawMaterial.objects.only(
                "warehouse_code", "category_id", "name"
            ).all()
            if rm.warehouse_code
        }

        for row in df.iter_rows(named=True):
            matnr = row["MATNR"]
            maktx = row.get("MAKTX", "")
            werks = (row.get("WERKS") or "").strip()
            if not matnr:
                continue

            plant_text = f" 工厂 {werks}" if werks else ""
            current = rm_map.get(matnr)
            if current is not None:
                cur_cat_id, cur_name = current
                if cur_cat_id != default_category.pk:
                    will_skip += 1
                    self.stdout.write(
                        f"   [~] 将跳过名称(已清洗): {maktx} ({matnr}) "
                        f"(当前: {cur_name}){plant_text}"
                    )
                else:
                    will_update += 1
                    self.stdout.write(
                        f"   [~] 将更新: {maktx} ({matnr}) "
                        f"(当前: {cur_name}){plant_text}"
                    )
            else:
                will_create += 1
                self.stdout.write(
                    f"   [+] 将创建: {maktx} ({matnr}){plant_text}"
                )

        self.stdout.write("")
        self.stdout.write(
            self.style.SUCCESS(
                f"[OK] 预览完成！共 {will_create + will_update + will_skip} 条 "
                f"(将创建 {will_create}, 将更新 {will_update}, "
                f"将跳过(已清洗) {will_skip})"
            )
        )

    # ------------------------------------------------------------------
    # live sync（Polars iter_slices 分批）
    # ------------------------------------------------------------------

    def _live_sync(self, df: pl.DataFrame, default_category):
        total = df.height
        created = 0
        updated = 0
        skipped_cleaned = 0
        errors = 0
        processed = 0

        # 预加载 物料编码 -> 当前分类ID, 用于跳过已清洗记录 (避免逐条查询)
        cat_map = {
            rm.warehouse_code: rm.category_id
            for rm in RawMaterial.objects.only("warehouse_code", "category_id").all()
            if rm.warehouse_code
        }

        for chunk_df in df.iter_slices(CHUNK_SIZE):
            for row in chunk_df.iter_rows(named=True):
                matnr = row["MATNR"]
                maktx = row.get("MAKTX", "")

                if not matnr:
                    self.stdout.write(
                        self.style.WARNING(
                            f"   [WARN] 物料编号为空，跳过: {maktx}"
                        )
                    )
                    errors += 1
                    continue

                try:
                    # 已清洗关联的记录 (category 不再是"未分类") 跳过, 保留文员数据
                    current_cat_id = cat_map.get(matnr)
                    if current_cat_id is not None and current_cat_id != default_category.pk:
                        skipped_cleaned += 1
                        continue

                    with transaction.atomic():
                        # defaults 不含 created_by：新建保持空，更新不得覆盖手工录入人。
                        obj, is_new = RawMaterial.objects.update_or_create(
                            warehouse_code=matnr,
                            defaults={
                                "name": maktx,
                                "category": default_category,
                            },
                        )
                    if is_new:
                        cat_map[matnr] = default_category.pk
                        created += 1
                    else:
                        updated += 1
                except Exception as e:
                    errors += 1
                    self.stdout.write(
                        self.style.ERROR(
                            f"   [ERR] 保存失败: {maktx} ({matnr}) — {e}"
                        )
                    )

            processed += chunk_df.height
            self.stdout.write(
                f"   进度: {processed}/{total} "
                f"(新建 {created}, 更新 {updated}, 跳过已清洗 {skipped_cleaned})"
            )

        linked = self._assign_plants(df)
        self.stdout.write("")
        self.stdout.write(
            self.style.SUCCESS(
                f"[OK] 同步完成！总计 {processed} 条, "
                f"新建 {created} 个, 更新 {updated} 个, "
                f"跳过已清洗 {skipped_cleaned} 个, 错误 {errors} 个, "
                f"写入工厂 {linked} 个料号"
            )
        )

    def _assign_plants(self, df: pl.DataFrame) -> int:
        """按料号把 ZMARC 的工厂整组写上。

        查询不按工厂过滤，本次返回的 WERKS 就是该料号的全部工厂。
        用 set 覆盖，SAP 里已经没有的工厂会卸掉。没返回的料号不动。
        工厂代码本地没有时只建代码，不改已有工厂的名称。
        已清洗的料号也写工厂，名称和分类仍由上面的循环跳过。
        """
        by_code: dict[str, set[str]] = {}
        for row in df.iter_rows(named=True):
            matnr = (row.get("MATNR") or "").strip()
            werks = (row.get("WERKS") or "").strip()
            if matnr and werks:
                by_code.setdefault(matnr, set()).add(werks)
        if not by_code:
            return 0

        plant_codes = {code for group in by_code.values() for code in group}
        plants = {
            plant.code: plant
            for plant in Plant.objects.filter(code__in=plant_codes)
        }
        missing = sorted(plant_codes - plants.keys())
        if missing:
            Plant.objects.bulk_create([Plant(code=code) for code in missing])
            plants.update({
                plant.code: plant
                for plant in Plant.objects.filter(code__in=missing)
            })

        materials = {
            material.warehouse_code: material
            for material in RawMaterial.objects.filter(warehouse_code__in=by_code)
        }
        linked = 0
        for matnr, codes in by_code.items():
            material = materials.get(matnr)
            if material is None:
                continue
            material.plants.set([plants[code] for code in sorted(codes)])
            linked += 1
        return linked

