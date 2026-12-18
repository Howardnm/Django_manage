"""协同成员适配。

模块声明「成员挂在哪条关系上」。引擎只在 ModuleAccessConfig 的
share_read / share_edit 打开时调用，不认识具体业务。
"""

from django.db.models import Q


class MemberShare:
    """指向 User 的关系路径，外加可选的额外条件。

    relations 例子：'members__user'、'project__sales_members__user'。
    extra_q(user, prefix) 返回 Q，用于列表过滤（组织负责人、无项目工单的创建人）。
    extra_match(obj, user) 用于对象级，和 relations 是或关系。
    """

    def __init__(self, *relations, extra_q=None, extra_match=None):
        self.relations = relations
        self.extra_q = extra_q
        self.extra_match = extra_match

    def q(self, user, prefix=''):
        """列表过滤。没有任何条件时匹配空集，避免误放行。"""
        query = Q()
        matched = False
        for path in self.relations:
            query |= Q(**{f'{prefix}{path}': user})
            matched = True
        if self.extra_q is not None:
            extra = self.extra_q(user, prefix)
            if extra is not None:
                query |= extra
                matched = True
        if not matched:
            return Q(pk__in=[])
        return query

    def matches(self, obj, user):
        """对象级：任一关系命中，或 extra_match 为真。"""
        for path in self.relations:
            if _relation_contains(obj, path, user):
                return True
        if self.extra_match is not None and self.extra_match(obj, user):
            return True
        return False


def _relation_contains(obj, path, user):
    """'project__members__user' → obj.project.members.filter(user=user)。"""
    parts = path.split('__')
    if len(parts) < 2:
        return False
    user_field = parts[-1]
    rel_name = parts[-2]
    current = obj
    for attr in parts[:-2]:
        if current is None:
            return False
        current = getattr(current, attr, None)
    if current is None:
        return False
    related = getattr(current, rel_name, None)
    if related is None:
        return False
    return related.filter(**{user_field: user}).exists()
