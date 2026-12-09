"""
需求清单 RFC 函数声明式定义。

当前已定义:
    RequirementsListQuery — 读取需求清单 (ZRFC_GET_REQUIREMENTS_LIST)
"""

from ..schemas import (
    RfcSchema,
    ImportParam,
    OutputTable,
    CharField,
    DecimalField,
    DateField,
)


class RequirementsListQuery(RfcSchema):
    """
    读取需求清单 (ZRFC_GET_REQUIREMENTS_LIST)。

    按物料、工厂读取 MRP 需求清单，可选 MRP 范围。返回 GT_MDEZX（MDEZ）。

    SAP 接口:
        - Import: IV_MATNR（必填）, IV_WERKS（必填）, IV_BERID（可选）
        - Export: E_RTYPE, E_RTMSG
        - Tables: GT_MDEZX

    必填只由调用方保证。Schema 不校验缺参；未传入的键不进参数字典。
    IV_BERID 不用时直接省略，不要传空字符串。
    物料号按库里的值传，不去前导零、也不补位。
    空表是否是 E 级、文案是什么，未实测前不设 msg_empty_texts。
    SORT0 文档标注为再计划日期（NUMC 8）。按 YYYYMMDD 解析；
    空串和 "00000000" 得到 None。若实测不是日期，改成 CharField。
    LIFNR / KUNNR / MD4KD / MD4LI / PLANR / EXTRA 文档均为 CHAR，原样保留，不去前导零。

    .call() 只返回 GT_MDEZX 行。要看 E_RTYPE / E_RTMSG 用 sap.call_structured。

    使用示例:
        from app_sap_services import sap
        from app_sap_services.definitions.requirements import RequirementsListQuery

        rows = sap.rfc(RequirementsListQuery).filter(
            iv_matnr="A02006000027",
            iv_werks="3011",
        ).call()
        # 需要 MRP 范围时再加 iv_berid="..."
        for row in rows:
            print(row.DAT00, row.DELB0, row.MNG01, row.MNG02, row.LGORT)
    """

    function_name = "ZRFC_GET_REQUIREMENTS_LIST"

    # E / A 抛 SAPBusinessError；S / I / 空串放行；W 只记日志。
    msg_type_field = "E_RTYPE"
    msg_text_field = "E_RTMSG"

    # ---- Import 标量参数（未传入的不进参数字典）----
    iv_matnr = ImportParam("IV_MATNR")   # 物料编码，必填
    iv_werks = ImportParam("IV_WERKS")   # 工厂，必填
    iv_berid = ImportParam("IV_BERID")   # MRP 范围，可选

    # ---- 输出表 GT_MDEZX（MDEZ，列顺序与接口文档一致）----
    class GT_MDEZX(OutputTable):
        DAT00 = DateField("日期")
        DELB0 = CharField("MRP元素")
        SORT0 = DateField("再计划日期")
        AUSKT = CharField("异常")
        MNG01 = DecimalField("收货数量或需求数量", decimals=3)
        MNG02 = DecimalField("可用量", decimals=3)
        VERID = CharField("生产版本")
        LGORT = CharField("库存地点")
        LIFNR = CharField("供应商或债权人的帐号")
        KUNNR = CharField("客户编号")
        MD4KD = CharField("用户名")
        MD4LI = CharField("供应商姓名")
        PLANR = CharField("计划段数")
        EXTRA = CharField("MRP元素数据")
