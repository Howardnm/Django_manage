/**
 * 把 C:\Windows\Fonts 里的轮廓字体配进 OnlyOffice。
 * .fon 点阵字体跳过。TTC 在项目外的 venv 里用 fontTools 拆开，不上传到网上。
 * 已在 AllFonts.js 里的字体名不覆盖。
 */
import { spawnSync } from "node:child_process";
import {
  existsSync,
  mkdirSync,
  readFileSync,
  writeFileSync,
} from "node:fs";
import os from "node:os";
import path from "node:path";
import vm from "node:vm";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const sdk = path.join(
  root,
  "static",
  "onlyoffice-web-comp",
  "public",
  "packages",
  "onlyoffice",
  "9.4.0-develop",
);
const fontsDir = path.join(sdk, "fonts");
const allFontsPath = path.join(sdk, "sdkjs", "common", "AllFonts.js");
const windowsFonts = process.env.WINDIR
  ? path.join(process.env.WINDIR, "Fonts")
  : "C:\\Windows\\Fonts";
const workDir = path.join(os.tmpdir(), "onlyoffice-font-unpack");
const venvRoot = path.join(os.tmpdir(), "onlyoffice-fonttools-venv");
const venvPython = path.join(venvRoot, "Scripts", "python.exe");
const XOR = [
  160, 102, 214, 32, 20, 150, 71, 250, 149, 105, 184, 80, 176, 65, 73, 72,
];

const EXTRACT_PY = String.raw`
import json, os, sys, traceback
from fontTools.ttLib import TTFont, TTCollection

REGULAR = {
    "regular", "normal", "roman", "book", "plain", "reg",
    "常规", "标准",
}

def collect(font):
    buckets = {1: [], 2: [], 4: [], 16: []}
    seen = {key: set() for key in buckets}
    table = font["name"] if "name" in font else None
    if table is None:
        return buckets
    for rec in table.names:
        if rec.nameID not in buckets:
            continue
        try:
            value = rec.toUnicode()
        except Exception:
            continue
        if not value:
            continue
        value = value.replace("\x00", "").strip()
        if not value or value in seen[rec.nameID]:
            continue
        seen[rec.nameID].add(value)
        buckets[rec.nameID].append(value)
    return buckets

def is_regular(subs, families, fulls):
    norm = {item.strip().lower() for item in subs if item.strip()}
    if not norm or norm & {item.lower() for item in REGULAR}:
        return True
    family_names = {item.strip().lower() for item in families}
    return any(item.strip().lower() in family_names for item in fulls)

def describe(ttf_path, origin):
    font = TTFont(ttf_path, recalcBBoxes=False, recalcTimestamp=False)
    try:
        names = collect(font)
    finally:
        font.close()
    return {
        "ttf": ttf_path,
        "origin": origin,
        "families": names[1],
        "subfamilies": names[2],
        "fulls": names[4],
        "typoFamilies": names[16],
        "regular": is_regular(names[2], names[1], names[4]),
    }

def main():
    source_dir, manifest_path, unpack_dir = sys.argv[1:4]
    os.makedirs(unpack_dir, exist_ok=True)
    faces = []
    failed = []
    fon = 0
    other = 0
    for name in sorted(os.listdir(source_dir)):
        path = os.path.join(source_dir, name)
        if not os.path.isfile(path):
            continue
        ext = os.path.splitext(name)[1].lower()
        try:
            if ext == ".fon":
                fon += 1
            elif ext in {".ttf", ".otf"}:
                faces.append(describe(path, name))
            elif ext in {".ttc", ".otc"}:
                collection = TTCollection(path)
                for index, font in enumerate(collection.fonts):
                    out = os.path.join(unpack_dir, "%s-%d.ttf" % (os.path.splitext(name)[0], index))
                    font.save(out)
                    font.close()
                    faces.append(describe(out, "%s#%d" % (name, index)))
            else:
                other += 1
        except Exception as exc:
            failed.append({"file": name, "error": str(exc)})
            traceback.print_exc()
    groups = {}
    for face in faces:
        key = face["families"][0] if face["families"] else face["origin"]
        groups.setdefault(key, []).append(face)
    for group in groups.values():
        if not any(face["regular"] for face in group):
            group[0]["regular"] = True
    with open(manifest_path, "w", encoding="utf-8") as handle:
        json.dump({"faces": faces, "failed": failed, "fon": fon, "other": other}, handle, ensure_ascii=False)
    print("faces", len(faces), "fon", fon, "other", other, "failed", len(failed))

if __name__ == "__main__":
    main()
`;

function ensurePython() {
  if (existsSync(venvPython)) {
    return venvPython;
  }
  const created = spawnSync("py", ["-3", "-m", "venv", venvRoot], {
    stdio: "inherit",
    shell: true,
  });
  if (created.status !== 0) {
    throw new Error("无法在项目外创建 fontTools 虚拟环境");
  }
  const installed = spawnSync(venvPython, ["-m", "pip", "install", "fonttools"], {
    stdio: "inherit",
  });
  if (installed.status !== 0) {
    throw new Error("fontTools 安装失败");
  }
  return venvPython;
}

function isRawOpenType(buffer) {
  if (buffer.length < 4) return false;
  const sig = buffer.readUInt32BE(0);
  if (sig === 0x00010000 || sig === 0x00000100) return true;
  const tag = buffer.toString("ascii", 0, 4);
  return tag === "OTTO" || tag === "true" || tag === "typ1";
}

function xorCopy(buffer) {
  const copy = Buffer.from(buffer);
  const length = Math.min(32, copy.length);
  for (let index = 0; index < length; index += 1) {
    copy[index] ^= XOR[index % XOR.length];
  }
  return copy;
}

function loadAllFonts(code) {
  const sandboxWindow = {
    setInterval() { return 0; },
    setTimeout() { return 0; },
    clearInterval() {},
    clearTimeout() {},
    addEventListener() {},
    removeEventListener() {},
    location: { href: "http://local/" },
    navigator: { userAgent: "node" },
    document: {
      addEventListener() {},
      createElement() {
        return { style: {}, appendChild() {}, setAttribute() {} };
      },
      querySelector() { return null; },
      documentElement: { style: {} },
    },
  };
  sandboxWindow.window = sandboxWindow;
  vm.runInNewContext(code, {
    window: sandboxWindow,
    console,
    document: sandboxWindow.document,
    navigator: sandboxWindow.navigator,
    location: sandboxWindow.location,
  }, { timeout: 15000 });
  return sandboxWindow;
}

function nextFontId(files, registry) {
  const used = [...files, ...Object.keys(registry)]
    .map((value) => Number(value))
    .filter((value) => Number.isInteger(value));
  return Math.max(1000, ...used) + 1;
}

function aliasesFor(face, taken) {
  const chosen = [];
  const add = (name) => {
    const cleaned = String(name || "").trim();
    if (!cleaned || taken.has(cleaned)) return;
    taken.add(cleaned);
    chosen.push(cleaned);
  };
  for (const name of face.fulls || []) add(name);
  if (face.regular) {
    for (const name of face.families || []) add(name);
    for (const name of face.typoFamilies || []) add(name);
  }
  return chosen;
}

function insertRegistry(code, entries) {
  const marker = 'window["__custom_font_registry__"] = {';
  const start = code.indexOf(marker);
  if (start < 0) {
    throw new Error("AllFonts.js 里没有 __custom_font_registry__");
  }
  const end = code.indexOf("\n};", start);
  if (end < 0) {
    throw new Error("找不到字体 registry 的结束位置");
  }
  let prefix = code.slice(0, end);
  const tail = prefix.trimEnd();
  if (!tail.endsWith(",") && !tail.endsWith("{")) {
    prefix = `${tail},`;
  }
  const block = entries
    .map((entry) => `  ${JSON.stringify(entry.id)}: ${JSON.stringify(entry.aliases)},`)
    .join("\n");
  return `${prefix}\n${block}${code.slice(end)}`;
}

function main() {
  if (!existsSync(allFontsPath) || !existsSync(fontsDir)) {
    throw new Error("缺少 OnlyOffice SDK，先按 README 克隆 static/onlyoffice-web-comp");
  }
  mkdirSync(workDir, { recursive: true });
  const python = ensurePython();
  const extractor = path.join(workDir, "extract_faces.py");
  const manifestPath = path.join(workDir, "manifest.json");
  const unpackDir = path.join(workDir, "faces");
  writeFileSync(extractor, EXTRACT_PY, "utf8");
  const extracted = spawnSync(
    python,
    [extractor, windowsFonts, manifestPath, unpackDir],
    { stdio: "inherit" },
  );
  if (extracted.status !== 0) {
    throw new Error("拆分字体失败");
  }

  const manifest = JSON.parse(readFileSync(manifestPath, "utf8"));
  const original = readFileSync(allFontsPath, "utf8");
  const loaded = loadAllFonts(original);
  const taken = new Set((loaded.__fonts_infos || []).map((row) => row[0]));
  for (const aliases of Object.values(loaded.__custom_font_registry__ || {})) {
    for (const alias of aliases || []) taken.add(alias);
  }
  let nextId = nextFontId(loaded.__fonts_files || [], loaded.__custom_font_registry__ || {});

  const added = [];
  const failed = [...manifest.failed];
  let ttfCount = 0;
  let ttcCount = 0;
  let skippedNamed = 0;

  for (const face of manifest.faces) {
    const aliases = aliasesFor(face, taken);
    if (aliases.length === 0) {
      skippedNamed += 1;
      continue;
    }
    try {
      const input = readFileSync(face.ttf);
      if (!isRawOpenType(input)) {
        throw new Error("不是裸 TTF/OTF");
      }
      const wire = xorCopy(input);
      const roundtrip = xorCopy(wire);
      if (!roundtrip.equals(input)) {
        throw new Error("XOR 往返校验失败");
      }
      const id = String(nextId);
      nextId += 1;
      writeFileSync(path.join(fontsDir, id), wire);
      added.push({ id, aliases, origin: face.origin });
      if (String(face.origin).includes("#")) ttcCount += 1;
      else ttfCount += 1;
      if (added.length % 25 === 0) {
        console.log(`已写入 ${added.length} 个字形…`);
      }
    } catch (error) {
      failed.push({ file: face.origin, error: error.message });
    }
  }

  if (added.length > 0) {
    writeFileSync(allFontsPath, insertRegistry(original, added), "utf8");
  }

  console.log("TTF 直接导入:", ttfCount);
  console.log("TTC 拆出后导入:", ttcCount);
  console.log("跳过 .fon:", manifest.fon);
  console.log("跳过非字体文件:", manifest.other);
  console.log("已有同名而跳过:", skippedNamed);
  console.log("失败:", failed.length);
  for (const item of failed) {
    console.log(`  ${item.file}: ${item.error}`);
  }
  if (added.length === 0) {
    throw new Error("没有写入任何新字体");
  }
  console.log(`registry 新增 ${added[0].id} … ${added[added.length - 1].id}`);
}

main();
