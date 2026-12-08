import os

import django

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'Django_manage.settings')
django.setup()

from app_sap_services import sap
from app_sap_services.definitions.requirements import RequirementsListQuery

rows = sap.rfc(RequirementsListQuery).filter(
    iv_matnr="A01005000037",
    iv_werks="3011",
).call()
# 需要 MRP 范围时再加 iv_berid="..."
for row in rows:
    print(row.DAT00, row.DELB0, row.SORT0, row.AUSKT, row.MNG01, row.MNG02, row.VERID, row.LGORT)