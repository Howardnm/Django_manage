from app_user.mixins import UnifiedAccessMixin

class NotificationAccessMixin(UnifiedAccessMixin):
    """通知模块权限管控。

    L1/L2/L4/L5 通过 module_code 从 ModuleAccessConfig (DB) 动态读取。
    """

    module_code = 'notification'
    module_name = '通知消息'
    module_description = (
        '通知消息。控制通知中心列表、单条与全部标已读。'
        '按收件人隔离，仅见自己的通知。'
    )
    module_notes = """
【视图】3 个（app_notification/views.py）
  · 通知中心列表（NotificationListView）
  · 单条标已读并跳落地页（MarkAsReadView）
  · 全部标已读（MarkAllAsReadView）
  · 三个视图的 permission_required 都是 []（仅 L1 + L2 准入）

【非视图消费点】
  · ⚠️ app_notification/context_processors.py:9,15 未走 mixin，直接
    Notification.objects.filter(recipient=request.user, unread=True)
    给全局模板注入未读数/列表 —— 与 mixin 隔离逻辑并行存在

【覆写方法】
  · get_queryset()（:14-20）：super() 之后再 .filter(recipient=request.user)
    —— 强制本人，叠加在基类隔离之上

【当前 DB 配置】快照，截至 2026-12-11，以 Admin 实际值为准
  role_groups = 全部 6 个角色组（配色/注塑/挤出/研发工程师/研发管理层/测试）
  L4=关  L5=关  所有者隔离=开  edit_mode=owner
  无 l4/l5_bypass_min_level

【注意】
  · 🔴 覆写对超管也生效（不判 is_superuser）→ 超管也只看到发给自己的通知。
    若「超管只看自己的通知」不是刻意设计，可删覆写改用 enforce_owner_isolation
    （超管会看到全部通知）
  · enforce_owner_isolation=True 时 clean() 会强制 edit_mode=owner
  · Notification.recipient 100% 有值，owner 隔离可用
"""
    user_link_fields = ['recipient']

    def get_queryset(self):
        """确保用户只能看到发送给自己的通知"""
        qs = super().get_queryset()
        if qs is None:
            return None
        return qs.filter(recipient=self.request.user)
