# app_attachment — 统一附件管理模块

## 1. 概述

替项目中各业务模块分散的附件上传/下载/删除逻辑，提供统一的管理能力。

**核心特性**：
- **GFK 多态关联** — 一个 `Attachment` 模型支持任意业务模块作为父对象
- **声明式注册** — 业务模块在 `apps.py` 中声明配置，零代码侵入
- **4D 权限适配** — 自动继承各模块的 `UnifiedAccessMixin` 权限策略
- **UUID 下载令牌** — 每个附件独立 UUID 下载链接，防 ID 枚举
- **HTMX 开箱即用** — 上传弹窗、列表刷新全部基于 HTMX，一行模板标签即可嵌入
- **通用分组** — `group_key` 字段支持按节点/阶段/类型等任意维度分组展示
- **CAD 在线预览** — STP/STEP/IGES 在新窗口旋转查看（浏览器端 OpenCascade WASM）
- **Office 只读预览** — Word / Excel / PowerPoint 及开放格式在新窗口只读打开（浏览器端 OnlyOffice，无 Document Server）

---

## 2. 模块结构

```
app_attachment/
├── models.py             # Attachment 统一模型（GFK）
├── configs.py            # AttachmentConfig 声明式配置数据类
├── registry.py           # 全局注册中心（model_class → config）
├── views.py              # CRUD 视图（列表/上传/下载/预览分发/删除）
├── forms.py              # AttachmentUploadForm 通用上传表单
├── urls.py               # URL 路由（app_name='attachment'）
├── utils.py              # PermissionAdapter 权限适配器
├── storage.py            # 文件路径生成器 + FileSystemStorage Monkey-patch
├── validators.py         # validate_file_size（50MB 限制）
├── signals.py            # post_delete 物理文件清理
├── admin.py              # Django Admin 管理界面
├── apps.py               # AppConfig（加载 signals）
├── templatetags/
│   └── attachment_tags.py # {% attachment_panel %}, {% attachment_url %}
└── README.md             # 本文档
```

模板文件：`templates/apps/app_attachment/`
```
_attachment_panel.html      # 完整附件面板（卡片 + 列表 + 弹窗）
_file_list.html             # 文件列表表格（HTMX 局部刷新）
_upload_modal.html          # 上传弹窗表单
_cad_preview_button.html    # 在线预览按钮（CAD / Office）
cad_preview.html            # CAD 全屏预览页（由 viewer 路由分发）
office_preview.html         # Office 只读预览页（由 viewer 路由分发）
```

静态资源：
```
static/js/common/cad-preview/         # 预览业务 JS（按功能拆文件，入口 index.js）
static/css/common/cad_preview.css
static/three/core-0.185.1/            # Three.js r185 ESM（module + core.min 同目录）+ OrbitControls（MIT）
static/three-mesh-bvh/core-0.9.14/    # CSG 依赖（MIT）
static/three-bvh-csg/core-0.0.18/     # 提交剖切时真切网格（MIT）
static/occt-import-js/core-0.0.23/    # OpenCascade WASM（LGPL-2.1，勿合并进业务 JS）
```

---

## 3. Attachment 模型字段

| 字段 | 类型 | 说明 |
|------|------|------|
| `content_type` | FK → ContentType | 父对象类型 |
| `object_id` | PositiveIntegerField | 父对象主键 |
| `parent` | GenericForeignKey | 父对象（ContentType + object_id） |
| `file` | FileField | 文件附件（最大 50MB） |
| `display_name` | CharField(200) | 显示名称（留空自动取文件名） |
| `description` | TextField | 备注/描述 |
| `category` | CharField(30) | 文件分类（如 TDS, MSDS, DRAWING） |
| `group_key` | CharField(100) | 分组标识（如 "node:15"） |
| `version` | PositiveIntegerField | 版本号（默认 1） |
| `uploader` | FK → User | 上传人 |
| `uploaded_at` | DateTimeField | 上传时间（自动） |
| `file_size` | BigIntegerField | 文件大小（字节，自动填充） |
| `download_token` | UUIDField | 下载令牌（唯一，自动生成） |
| `is_deleted` | BooleanField | 软删除标记 |

**数据库索引**：
- `(content_type, object_id)` — 查询父对象的所有附件
- `(content_type, object_id, category)` — 按分类筛选
- `(content_type, object_id, group_key)` — 按分组筛选
- `(uploader)` — 按上传人筛选

---

## 4. 快速开始 — 为新模块注册附件功能

### 4.1 在 `apps.py` 中注册

```python
# app_your_module/apps.py
from django.apps import AppConfig

class AppYourModuleConfig(AppConfig):
    name = 'app_your_module'

    def ready(self):
        from app_attachment.registry import register_attachment
        from app_attachment.configs import AttachmentConfig
        from app_your_module.models import YourModel
        from app_your_module.mixins import YourAccessMixin

        register_attachment(AttachmentConfig(
            parent_model=YourModel,                          # 必填：父模型类
            access_mixin=YourAccessMixin,                    # 必填：权限 Mixin
            view_permission='app_your_module.view_yourmodel',  # 必填
            add_permission='app_your_module.change_yourmodel', # 必填
            delete_permission='app_your_module.change_yourmodel', # 必填
            categories=[                                     # 可选：文件分类
                ('REPORT', '测试报告'),
                ('DATA', '实验数据'),
                ('OTHER', '其他文件'),
            ],
            folder_id_resolver=lambda obj: str(obj.pk),      # 推荐：文件夹 ID
            max_attachments=50,                               # 可选：附件上限
        ))
```

### 4.2 在详情页模板中嵌入附件面板

```django
{% load attachment_tags %}
{% attachment_panel object %}
```

一行代码即可获得完整的附件上传/下载/删除 UI。

---

## 5. 模板标签

### 5.1 `{% attachment_panel parent_obj %}`

渲染完整的附件管理面板（文件列表 + 上传按钮 + 上传弹窗）。

```django
{% load attachment_tags %}
{% attachment_panel project %}
{% attachment_panel material %}
{% attachment_panel repo %}
```

### 5.2 `{% attachment_url parent_obj 'TDS' %}`

获取指定分类第一个附件的下载链接。

```django
{% load attachment_tags %}
{% attachment_url material 'TDS' as tds_url %}
{% if tds_url %}
    <a href="{{ tds_url }}" target="_blank">下载 TDS</a>
{% endif %}
```

---

## 6. URL API

| 方法 | URL | 说明 |
|------|-----|------|
| GET | `/attachment/<ct_id>/<obj_id>/` | 附件列表（HTMX 返回 `_file_list.html`，普通请求返回 `_attachment_panel.html`） |
| GET | `/attachment/<ct_id>/<obj_id>/upload/` | 上传表单（弹窗内容） |
| POST | `/attachment/<ct_id>/<obj_id>/upload/` | 处理文件上传 |
| GET | `/attachment/download/<token>/` | 安全下载（UUID token 校验 + 权限检查） |
| GET | `/attachment/viewer/<token>/` | 通用在线预览分发（按 `preview_kind` 选模板：cad3d / office） |
| POST | `/attachment/delete/<pk>/` | 软删除附件 |

**URL 名称**: `app_name = 'attachment'`

```django
{% url 'attachment:list' ct_id obj_id %}
{% url 'attachment:upload' ct_id obj_id %}
{% url 'attachment:download' token=att.download_token %}
{% url 'attachment:viewer' token=att.download_token %}
{% url 'attachment:delete' att.pk %}
```

---

## 7. AttachmentConfig 完整配置参考

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `parent_model` | `type` | ✅ | 业务父模型类 |
| `access_mixin` | `type` | ✅ | 权限 Mixin 类 |
| `view_permission` | `str` | ✅ | 查看附件的 Django 权限码 |
| `add_permission` | `str` | ✅ | 上传附件的 Django 权限码 |
| `delete_permission` | `str` | ✅ | 删除附件的 Django 权限码 |
| `categories` | `List[Tuple]` | | 文件分类选项，默认 `[('OTHER', '其他文件')]` |
| `permission_parent_chain` | `str` | | 权限穿透链，如 `'project'` |
| `max_attachments` | `int` | | 附件数量上限，`None` = 不限 |
| `allow_upload` | `bool` | | 是否显示上传按钮，默认 `True` |
| `allow_delete` | `bool` | | 是否显示删除按钮，默认 `True` |
| `group_field` | `str` | | 分组字段名，非空时启用分组 |
| `group_label` | `str` | | 分组字段标签，默认 `'关联节点'` |
| `group_choices_resolver` | `Callable` | | 分组选项回调：`(parent) -> [(key, label)]` |
| `folder_id_resolver` | `Callable` | | 文件夹 ID 回调：`(parent) -> str` |

---

## 8. 权限系统

`PermissionAdapter` 按以下顺序执行 5 维权限检查：

| 步骤 | 维度 | 检查内容 |
|------|------|---------|
| 1 | 认证 | 未登录 → `PermissionDenied` (403) |
| 2 | 超管 | `is_superuser` → 直接放行 |
| 3 | 身份角色 | `user.user_type in mixin.identity_required` |
| 4 | 用户等级 | `user.user_level >= mixin.min_level_required` |
| 5 | Django 权限码 | `user.has_perm(config.view_permission)` |
| 6 | 对象级 | `mixin.check_object_permission(obj)` — L4 部门隔离 + L5 工作组 |

`permission_parent_chain` 示例：
- ProjectRepository 的附件：权限检查对象是 `repo.project`（Project 模型）
- FormulaTestResult 的附件：权限检查对象是 `result.formula`（LabFormula 模型）

---

## 9. 文件存储

`storage.py` 中的 `upload_file_path` 生成如下路径：

```
upload_files/<model_name>/<folder_id>/<YYYY-MM-DD>/<filename.ext>
```

- `model_name`：父对象的 model_name
- `folder_id`：由 `config.folder_id_resolver(parent)` 计算（默认 `parent.pk`）
- 文件名冲突时自动追加 `(1)`, `(2)` 数字后缀

各模块的 `folder_id` 示例：

| 模块 | folder_id | 路径示例 |
|------|-----------|---------|
| MaterialLibrary | `m.pk` | `upload_files/materiallibrary/42/2026-06-16/spec.pdf` |
| ProjectRepository | `repo.project.pk` | `upload_files/projectrepository/7/2026-06-16/drawing.dwg` |
| OEM | `o.pk` | `upload_files/oem/3/2026-06-16/standard.pdf` |

---

## 10. 安全

### 10.1 下载令牌

每个附件创建时自动生成唯一 `download_token` (UUID4)。下载时必须提供正确 token：

```
/attachment/download/550e8400-e29b-41d4-a716-446655440000/
```

- 无效 token → **403**（不区分"不存在"和"无权访问"）
- 有效 token + 无权限 → **403**
- 有效 token + 有权限 → 文件流

### 10.2 操作权限

| 操作 | 权限检查 |
|------|---------|
| 查看列表 | `config.view_permission` |
| 下载文件 | `config.view_permission` + 对象级权限 |
| 上传文件 | `config.add_permission` + 对象级权限 |
| 删除文件 | `config.delete_permission` + 对象级权限 |

### 10.3 软删除

删除操作仅设置 `is_deleted=True`，不删除数据库记录和物理文件。可配合 `django-cleanup` 实现物理文件清理。

---

## 11. 高级用法

### 11.1 按项目节点分组

```python
register_attachment(AttachmentConfig(
    parent_model=ProjectRepository,
    # ...
    group_field='node_id',
    group_label='关联项目节点',
    group_choices_resolver=lambda repo: [
        (f"node:{n.pk}", f"{n.get_stage_display()}" +
         (f" (第{n.round}轮)" if n.round > 1 else ""))
        for n in repo.project.nodes.all().order_by('order')
    ],
    folder_id_resolver=lambda repo: str(repo.project.pk),
))
```

### 11.2 View 中手动查询附件

```python
from django.contrib.contenttypes.models import ContentType
from app_attachment.models import Attachment

ct = ContentType.objects.get_for_model(my_object)
attachments = Attachment.objects.filter(
    content_type=ct,
    object_id=my_object.pk,
    is_deleted=False,
).order_by('-uploaded_at')
```

### 11.3 构建自定义分组展示页

参考 `app_repository/views/ProjectRepository.py` 中的 `ProjectFileDetailView`，展示了按 `group_key` 分组的完整模式。

---

## 12. CAD 在线预览（STP / STEP / IGES）

附件列表对 `.stp` / `.step` / `.igs` / `.iges` 显示「3D 预览」按钮，新窗口打开 viewer 页，可旋转 / 缩放 / 平移，并支持装配结构树（搜索、显隐过滤、件数统计）、六面视图与视轴旋转、正交投影、网格/轴线、线框、X 射线透视、旋转中心、剖切（打开面板不自动切；须先选零件，Ctrl 可多选；「添加剖切」只开 GPU 预览和切刀，拖滑条不改三角网；「提交切削」才用 three-bvh-csg 封口差运算真切网格并隐藏切刀，失败件回退 GPU；可叠多条，列表点选可再改再提交；只切所选，不切整模；XYZ 预设 / 任意角 / 翻转；新建过旋转中心；切面 bake 在零件上，爆炸后残缺跟着走）、爆炸图（径向 / X / Y / Z + 等距拉开，可选零件中心）、量测（点到点距离、可连续多条、三角顶点吸附且吸附范围随缩放变细，尺寸线跟零件走、选中件包围盒，读数按毫米）、深色画布、零件换色、截图面板（量测/网格/高亮/透明底、精度与边长，面板内导出 PNG）、光照（区域平行光 / 点光源，方位与距离可调；光泽预设 + 粗糙度 / 金属度 / 清漆可单独调）。解析在浏览器 Web Worker 中完成（occt-import-js WASM），不占用 Django worker。列表页不加载 Three.js / WASM / CSG。

渲染走 Three.js r185（`static/three/core-0.185.1/`，ESM import map；`three.module.min.js` 与同目录 `three.core.min.js` 必须同时存在）。业务脚本在 `static/js/common/cad-preview/`，入口 `index.js`。引擎加载失败时动态 import 的 catch 会显示错误遮罩，不再停在「正在加载 3D 引擎…」。色彩管理跟 r185 默认（sRGB，物理灯光，不再 ×π）：实体用 `MeshPhysicalMaterial`；光照面板可单独调粗糙度 / 金属度 / 清漆 / 清漆粗糙度，光泽滑条是一键预设。主光按物理单位加倍，半球光补暗部，ACES 提亮高光。点光源强度按到模型中心的距离平方补偿，避免毫米级模型在物理衰减下几乎全黑。

| 项 | 说明 |
|----|------|
| 入口 | 附件列表 / 项目资料库的预览按钮 → `target="_blank"` 打开 viewer |
| 全屏 | `GET /attachment/viewer/<token>/`（`attachment:viewer`），按 `Attachment.preview_kind` 分发模板；独立页面，不套 `base.html`（无侧栏/顶栏） |
| 权限 | 与下载相同（UUID token + 父对象 view 权限）；无权限 403 |
| 不支持的类型 | viewer 返回 **404**（例如对 PDF 打开该 URL） |
| 上限 | 上传仍为 50MB；大于 20MB 会提示解析可能较慢，复杂模型可能因 WASM 内存失败 |
| 许可证 | Three.js / three-mesh-bvh / three-bvh-csg MIT；occt-import-js **LGPL-2.1**（独立 js/wasm 动态加载，勿合并进业务脚本） |

`preview_kind` 现有 `'cad3d'` 与 `'office'`。以后加 PDF / 图片预览：在模型中返回新 kind，并往 `VIEWER_TEMPLATES` 登记模板，URL 不用改。

预览剖切只走 GPU `clippingPlanes`。提交后用 three-bvh-csg `SUBTRACTION` 改三角网（封口差，实体自带切口面）。开壳或非流形 STEP 可能失败，该件保留 GPU 切开，整页不崩。无薄片、无切口补面开关。只切所选零件（Ctrl 多选），不切整模。提交后线框按 CSG 保留的 B-rep 面分组重建（每面 `EdgesGeometry` 180°），未切面保持 CAD 轮廓，切口只出新边界，不把整网三角边画出来。

不在范围内：DWG/DXF、服务端 tessellation。

---

## 12.1 Office 只读预览

附件列表对办公格式显示「预览」，新窗口打开。顶栏用单实例示例那一套（上传、新建、导出、打印日志、只读、语言、主题），不用页面自带的标题栏。编辑只发生在浏览器里，不回写服务器，也不切换外部资源地址。编辑器不需要 OnlyOffice Document Server。

整包（组件源码 + SDK）放在 `static/onlyoffice-web-comp/`，由本仓库跟踪。`static/` 已在 `STATICFILES_DIRS` 中，不用改 settings。浏览器只请求本站；上游角标里的 jsDelivr 地址在打包时换成 `static/images/office-preview-logo.svg`。

```bash
git clone --depth 1 https://github.com/electroluxcode/onlyoffice-web-comp.git static/onlyoffice-web-comp
git -C static/onlyoffice-web-comp fetch --depth 1 origin 99dbe255893b82fba46b82b337c571eb7d41f668
git -C static/onlyoffice-web-comp checkout FETCH_HEAD
node scripts/build_office_preview.mjs
node scripts/register_chinese_fonts.mjs
```

`register_chinese_fonts.mjs` 把本机中文字体按字体族打成 TTC，写进 SDK 的 `fonts/` 和 `AllFonts.js`。同一族只占字体列表的一项，粗体在文件里的下一个序号，点加粗才会变粗。fontTools 在系统临时目录的独立虚拟环境里。重新克隆 SDK 之后要再跑一次。

接入时的提交是 `99dbe255`。换上游版本时先核对 `public/packages/onlyoffice/9.4.0-develop/` 仍在，再重新打包。

| 项 | 说明 |
|----|------|
| 格式 | Word：docx doc docm odt rtf txt；表格：xlsx xls ods csv；演示：pptx ppt odp |
| 编辑器种类 | 上面三类分别对应 `DOCX` / `XLSX` / `PPTX`，不是按每个后缀各起一个编辑器 |
| 入口 | 与 CAD 相同的 viewer URL，`preview_kind == 'office'` |
| 权限 | 与下载相同；PDF 等不支持的类型仍是 404 |
| 许可证 | 组件仓库是 **AGPL-3.0**（见 `static/onlyoffice-web-comp/LICENSE`）。SDK 来自 OnlyOffice Developer Edition 9.4。内网提供给用户使用前需自行确认许可证 |

不在范围内：编辑后保存回附件、PDF 预览、Document Server。

---

## 13. 已注册模块清单

| 模块 | 父模型 | 文件夹解析 |
|------|--------|-----------|
| `app_basic_research` | `ResearchProject` | `str(p.pk)` |
| `app_formula` | `LabFormula` | `str(f.pk)` |
| `app_formula` | `FormulaTestResult` | `str(t.formula.pk)` |
| `app_material` | `MaterialLibrary` | `str(m.pk)` |
| `app_process` | `ScrewCombination` | `str(s.pk)` |
| `app_process` | `ProcessProfile` | `str(p.pk)` |
| `app_raw_material` | `RawMaterial` | `str(m.pk)` |
| `app_repository` | `ProjectRepository` | `str(repo.project.pk)` |
| `app_repository` | `OEM` | `str(o.pk)` |
| `app_trial_production` | `TestingOrder` | `str(t.pk)` |
