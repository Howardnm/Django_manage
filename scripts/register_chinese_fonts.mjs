/**
 * 中文字体按字重拆成单独的 TTF，登记到 OnlyOffice。
 * 常规和粗体是不同文件，B / I 才能真正换字形。
 * fontTools 用系统临时目录里的虚拟环境，不进项目 .venv。
 */
import { spawnSync } from "node:child_process";
import { existsSync, mkdirSync, readdirSync, readFileSync, unlinkSync, writeFileSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const sdk = path.join(root, "static/onlyoffice-web-comp/public/packages/onlyoffice/9.4.0-develop");
const fontsDir = path.join(sdk, "fonts");
const allFontsPath = path.join(sdk, "sdkjs/common/AllFonts.js");
const windowsFonts = process.env.WINDIR ? path.join(process.env.WINDIR, "Fonts") : "C:\\Windows\\Fonts";
const workDir = path.join(os.tmpdir(), "onlyoffice-chinese-ttc");
const python = path.join(os.tmpdir(), "onlyoffice-fonttools-venv", "Scripts", "python.exe");
const XOR = [160, 102, 214, 32, 20, 150, 71, 250, 149, 105, 184, 80, 176, 65, 73, 72];

const EXTRACT_PY = String.raw`
import json, os, re, sys, traceback
from fontTools.ttLib import TTCollection, TTFont

DROP_TABLES = ["hdmx", "LTSH", "VDMX", "kern", "MERG", "meta", "GDEF", "GPOS"]

def strip_tables(font):
    for tag in DROP_TABLES:
        if tag in font:
            del font[tag]

LANGS = {1033, 2052, 1028}
CN = re.compile(
    r"[\u4e00-\u9fff]|simsun|nsimsun|yahei|jhenghei|fangsong|kaiti|simhei|dengxian|mingliu|pmingliu|"
    r"noto (sans|serif) sc|st(song|kaiti|xihei|fangsong|hupo|liti|xingkai|xinwei|zhongsong|caiyun)|"
    r"lishu|youyuan|fzshu|fzyao|^hy[a-z]",
    re.I,
)
WEIGHT = re.compile(r"\s+(Light|Semilight|SemiLight|Semibold|SemiBold|Medium|ExtraLight|Extra Light|Demibold|DemiBold|Black)$", re.I)

def text_of(record):
    try:
        value = record.toUnicode()
    except Exception:
        return ""
    return (value or "").replace("\x00", "").strip()

def names_of(font):
    buckets = {1: [], 2: []}
    if "name" not in font:
        return buckets
    seen = {1: set(), 2: set()}
    for rec in font["name"].names:
        if rec.nameID not in buckets or rec.platformID != 3 or rec.langID not in LANGS:
            continue
        value = text_of(rec)
        if not value or value in seen[rec.nameID]:
            continue
        seen[rec.nameID].add(value)
        buckets[rec.nameID].append((rec.langID, value))
    return buckets

def pick(records, lang):
    for item_lang, value in records:
        if item_lang == lang:
            return value
    return records[0][1] if records else ""

def style_of(subfamily):
    lower = (subfamily or "").strip().lower()
    italic = "italic" in lower or "oblique" in lower
    bold = bool(re.search(r"\b(bold|negreta)\b", lower))
    if bold and italic:
        return "boldItalic"
    if italic:
        return "italic"
    if bold:
        return "bold"
    return "regular"

def is_chinese(family_names):
    return any(CN.search(value) for _lang, value in family_names)

def base_name(name):
    return WEIGHT.sub("", name).strip() or name

def collect_faces(source_dir, unpack_dir):
    os.makedirs(unpack_dir, exist_ok=True)
    faces = []
    failed = []
    for name in sorted(os.listdir(source_dir)):
        path = os.path.join(source_dir, name)
        if not os.path.isfile(path):
            continue
        ext = os.path.splitext(name)[1].lower()
        try:
            if ext in {".ttf", ".otf"}:
                font = TTFont(path, recalcBBoxes=False, recalcTimestamp=False)
                named = names_of(font)
                font.close()
                if is_chinese(named[1]):
                    faces.append({"path": path, "origin": name, "names": named})
            elif ext in {".ttc", ".otc"}:
                collection = TTCollection(path)
                for index, font in enumerate(collection.fonts):
                    named = names_of(font)
                    if not is_chinese(named[1]):
                        font.close()
                        continue
                    out = os.path.join(unpack_dir, "%s-%d.ttf" % (os.path.splitext(name)[0], index))
                    font.save(out)
                    font.close()
                    faces.append({"path": out, "origin": "%s#%d" % (name, index), "names": named})
        except Exception as exc:
            failed.append({"file": name, "error": str(exc)})
            traceback.print_exc()
    return faces, failed

def main():
    source_dir, manifest_path, out_dir, unpack_dir, taken_path = sys.argv[1:6]
    os.makedirs(out_dir, exist_ok=True)
    taken = set(json.load(open(taken_path, encoding="utf-8")))
    faces, failed = collect_faces(source_dir, unpack_dir)
    groups = {}
    order = []
    for face in faces:
        en = pick(face["names"][1], 1033) or pick(face["names"][1], 1028) or face["origin"]
        base = base_name(en)
        if base not in groups:
            groups[base] = []
            order.append(base)
        face["family_en"] = en
        face["family_zh"] = pick(face["names"][1], 2052) or pick(face["names"][1], 1028)
        face["base"] = base
        face["style"] = style_of(pick(face["names"][2], 1033))
        groups[base].append(face)

    families = []
    next_id = 1006
    for base in order:
        members = groups[base]
        primary = [face for face in members if face["family_en"] == base]
        extras = [face for face in members if face["family_en"] != base]
        slots = {}
        for face in primary:
            slots.setdefault(face["style"], face)
        if "regular" not in slots and primary:
            slots["regular"] = primary[0]
        rows = []
        assigned = {}
        def assign(face):
            if face is None:
                return None
            key = face["path"]
            if key not in assigned:
                assigned[key] = face
            return key
        regular_key = assign(slots.get("regular"))
        bold_key = assign(slots.get("bold"))
        italic_key = assign(slots.get("italic"))
        bold_italic_key = assign(slots.get("boldItalic"))
        if regular_key is not None:
            source = slots.get("regular") or primary[0]
            names = []
            for value in (source.get("family_zh"), source.get("family_en")):
                if value and value not in names and value not in taken:
                    names.append(value)
            if names:
                rows.append({
                    "names": names,
                    "regular": regular_key,
                    "bold": bold_key or regular_key,
                    "italic": italic_key or regular_key,
                    "boldItalic": bold_italic_key or bold_key or regular_key,
                })
        for face in extras:
            key = assign(face)
            names = []
            for value in (face["family_zh"], face["family_en"]):
                if value and value not in names and value not in taken:
                    names.append(value)
            if not names:
                continue
            rows.append({"names": names, "regular": key, "bold": key, "italic": key, "boldItalic": key})
        if not rows:
            continue
        faces_out = []
        for key, face in assigned.items():
            file_id = str(next_id)
            next_id += 1
            out = os.path.join(out_dir, file_id + ".ttf")
            font = TTFont(face["path"], recalcBBoxes=False, recalcTimestamp=False)
            strip_tables(font)
            font.save(out)
            font.close()
            faces_out.append({"id": file_id, "path": out, "key": key})
        id_of = {item["key"]: item["id"] for item in faces_out}
        for row in rows:
            for slot in ("regular", "bold", "italic", "boldItalic"):
                row[slot] = id_of[row[slot]]
        families.append({"base": base, "rows": rows, "files": faces_out})
        print(base, "files", len(faces_out), "rows", len(rows))
    with open(manifest_path, "w", encoding="utf-8") as handle:
        json.dump({"families": families, "failed": failed}, handle, ensure_ascii=False)
    print("families", len(families), "failed", len(failed))

if __name__ == "__main__":
    main()
`;

function xorFile(source, target) {
  const bytes = readFileSync(source);
  const length = Math.min(32, bytes.length);
  for (let index = 0; index < length; index += 1) {
    bytes[index] ^= XOR[index % XOR.length];
  }
  writeFileSync(target, bytes);
}

function existingNames(code) {
  const marker = 'window["__custom_font_registry__"] = {';
  const start = code.indexOf(marker);
  const end = code.indexOf("\n};", start);
  const block = code.slice(start, end);
  return [...block.matchAll(/"((?:\\.|[^"\\])*)"/g)].map((match) => JSON.parse(`"${match[1]}"`)).filter((item) => !/^\d+$/.test(item));
}

function patchAllFonts(code, families) {
  const crlf = code.includes("\r\n");
  code = code.replace(/\r\n/g, "\n");
  const marker = 'window["__custom_font_registry__"] = {';
  const start = code.indexOf(marker);
  const end = code.indexOf("\n};", start);
  if (start < 0 || end < 0) throw new Error("找不到字体 registry");
  const current = code.slice(start + marker.length, end).replace(
    /^\s*"(\d+)":[\s\S]*?,\n/gm,
    (all, id) => (Number(id) >= 1006 ? "" : all),
  ).trimEnd();
  const prefix = current.endsWith(",") || current.endsWith("{") ? current : `${current},`;
  const added = families.flatMap((family) => family.files.map((file) => {
    const rows = family.rows.map((row) => ({
      names: row.names,
      regular: row.regular,
      bold: row.bold,
      italic: row.italic,
      boldItalic: row.boldItalic,
    }));
    return `  ${JSON.stringify(file.id)}: ${JSON.stringify({ rows })},`;
  })).join("\n");
  let next = `${code.slice(0, start + marker.length)}\n${prefix}\n${added}\n${code.slice(end)}`;
  const listFontNames = `function listFontNames(entry) {
    if (Array.isArray(entry)) {
      return entry;
    }
    if (!entry || typeof entry !== "object") {
      return [];
    }
    if (entry.aliases) {
      return entry.aliases;
    }
    var names = [];
    var rows = entry.rows || [];
    for (var rowIndex = 0; rowIndex < rows.length; rowIndex++) {
      var rowNames = rows[rowIndex].names || [];
      for (var nameIndex = 0; nameIndex < rowNames.length; nameIndex++) {
        if (rowNames[nameIndex] && names.indexOf(rowNames[nameIndex]) < 0) {
          names.push(rowNames[nameIndex]);
        }
      }
    }
    return names;
  }`;
  const oldList = `function listFontNames(entry) {
    if (Array.isArray(entry)) {
      return entry;
    }
    if (entry && entry.aliases) {
      return entry.aliases;
    }
    return [];
  }`;
  const oldListCrlf = oldList.replace(/\n/g, "\r\n");
  if (next.includes(oldList)) next = next.replaceAll(oldList, listFontNames);
  if (next.includes(oldListCrlf)) next = next.replaceAll(oldListCrlf, listFontNames.replace(/\n/g, "\r\n"));
  const oldListCall = "var list = listFontNames(registry[id]);";
  if (!next.includes(oldListCall)) throw new Error("找不到字体名称读取");
  next = next.replace(oldListCall, "var entry = registry[id];\n    var list = onlyOfficeRegistryNames(entry);");
  const oldRow = "var row = [name, fileIndex, 0, -1, -1, -1, -1, -1, -1];";
  const newRow = `var row = entry && entry.rows
        ? null
        : [name, fileIndex, 0, -1, -1, -1, -1, -1, -1];`;
  if (!next.includes(oldRow)) throw new Error("找不到字体下标写入");
  next = next.replace(oldRow, newRow);
  const oldLoopEnd = `      if (idx >= 0) {
        infos[idx] = row;
      } else {
        infos.push(row);
      }
    }
  }`;
  const newLoopEnd = `      if (!row || idx >= 0) {
        continue;
      }
      infos.push(row);
    }
    if (entry && entry.rows) {
      for (var familyIndex = 0; familyIndex < entry.rows.length; familyIndex++) {
        var family = entry.rows[familyIndex];
        function faceIndex(faceId) {
          if (files.indexOf(faceId) < 0) files.push(faceId);
          return files.indexOf(faceId);
        }
        var regularFile = faceIndex(family.regular || id);
        var boldFile = faceIndex(family.bold || family.regular || id);
        var italicFile = faceIndex(family.italic || family.regular || id);
        var boldItalicFile = faceIndex(family.boldItalic || family.bold || family.regular || id);
        var familyNames = family.names || [];
        for (var familyNameIndex = 0; familyNameIndex < familyNames.length; familyNameIndex++) {
          var familyName = familyNames[familyNameIndex];
          if (!familyName || findInfoIndex(familyName) >= 0) {
            continue;
          }
          var italicIndex = italicFile === regularFile ? -1 : italicFile;
          var boldIndex = boldFile === regularFile ? -1 : boldFile;
          var boldItalicIndex = boldItalicFile === regularFile ? -1 : boldItalicFile;
          infos.push([familyName, regularFile, 0, italicIndex, italicIndex < 0 ? -1 : 0, boldIndex, boldIndex < 0 ? -1 : 0, boldItalicIndex, boldItalicIndex < 0 ? -1 : 0]);
        }
      }
    }
  }`;
  if (!next.includes(oldLoopEnd)) throw new Error("找不到字体同步循环结尾");
  next = next.replace(oldLoopEnd, newLoopEnd);
  return crlf ? next.replace(/\n/g, "\r\n") : next;
}

function main() {
  if (!existsSync(python)) throw new Error("缺少项目外的 fontTools 虚拟环境");
  if (!existsSync(allFontsPath)) throw new Error("缺少 OnlyOffice SDK");
  mkdirSync(workDir, { recursive: true });
  for (const name of readdirSync(fontsDir)) {
    if (/^1\d{3}$/.test(name) && Number(name) >= 1006) unlinkSync(path.join(fontsDir, name));
  }
  const code = readFileSync(allFontsPath, "utf8");
  const takenPath = path.join(workDir, "taken.json");
  writeFileSync(takenPath, JSON.stringify(existingNames(code)));
  const extractor = path.join(workDir, "build_ttc.py");
  const manifestPath = path.join(workDir, "manifest.json");
  writeFileSync(extractor, EXTRACT_PY);
  const run = spawnSync(python, [
    extractor,
    windowsFonts,
    manifestPath,
    path.join(workDir, "ttc"),
    path.join(workDir, "faces"),
    takenPath,
  ], { stdio: "inherit" });
  if (run.status !== 0) throw new Error("打包中文字体失败");
  const manifest = JSON.parse(readFileSync(manifestPath, "utf8"));
  for (const family of manifest.families) {
    for (const file of family.files) xorFile(file.path, path.join(fontsDir, file.id));
  }
  writeFileSync(allFontsPath, patchAllFonts(readFileSync(allFontsPath, "utf8"), manifest.families));
  console.log("registered families", manifest.families.length);
  for (const item of manifest.failed || []) console.log("failed", item.file, item.error);
}

main();
