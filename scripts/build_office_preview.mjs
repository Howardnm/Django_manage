/**
 * 从 static/onlyoffice-web-comp 整包打出浏览器 ESM。
 * 不安装 Next 演示站。exceljs 只为 CSV 转 xlsx，装到临时目录再打进包。
 * 上游角标指向 jsDelivr，打包后换成项目内的 /static/images/office-preview-logo.svg。
 */
import { spawnSync } from 'node:child_process';
import { existsSync, mkdirSync, readdirSync, readFileSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const vendor = path.join(root, 'static', 'onlyoffice-web-comp');
const entry = path.join(vendor, 'src', 'components', 'onlyoffice-web-comp', 'index.ts');
const sdkRoot = path.join(vendor, 'public', 'packages', 'onlyoffice', '9.4.0-develop');
const required = [
  entry,
  path.join(sdkRoot, 'web-apps', 'apps', 'api', 'documents', 'api.js'),
  path.join(sdkRoot, 'x2t', 'x2t.wasm'),
  path.join(sdkRoot, 'sdkjs', 'common', 'AllFonts.js'),
];
const outDir = path.join(vendor, 'dist');
const outFile = path.join(outDir, 'onlyoffice-manager.js');
const workerEntry = path.join(
  vendor,
  'src',
  'components',
  'onlyoffice-web-comp',
  'internal',
  'editor',
  'x2t.worker.ts',
);
const workerFile = path.join(outDir, 'x2t.worker.js');
const excelRoot = path.join(tmpdir(), 'onlyoffice-exceljs');
const excelEntry = path.join(excelRoot, 'node_modules', 'exceljs', 'dist', 'exceljs.min.js');
const localLogo = '/static/images/office-preview-logo.svg';
const cdnLogo = 'https://cdn.jsdelivr.net/npm/simple-icons@9.21.0/icons/microsoftoffice.svg';

for (const file of required) {
  if (!existsSync(file)) {
    console.error('缺少整包文件，先按 app_attachment/README.md 克隆：\n' + file);
    process.exit(1);
  }
}

if (!existsSync(excelEntry)) {
  mkdirSync(excelRoot, { recursive: true });
  const npm = spawnSync(
    'npm',
    ['install', '--prefix', excelRoot, 'exceljs@4.4.0'],
    { stdio: 'inherit', shell: true },
  );
  if (npm.status !== 0) {
    process.exit(npm.status ?? 1);
  }
}

mkdirSync(outDir, { recursive: true });
const excelAlias = `--alias:exceljs/dist/exceljs.min=${excelEntry.replace(/\\/g, '/')}`;

function bundle(entryFile, outfile) {
  const build = spawnSync(
    'npx',
    [
      '--yes',
      'esbuild',
      entryFile,
      '--bundle',
      '--format=esm',
      '--platform=browser',
      '--target=es2020',
      excelAlias,
      `--outfile=${outfile}`,
    ],
    { stdio: 'inherit', shell: true, cwd: root },
  );
  if (build.status !== 0) {
    process.exit(build.status ?? 1);
  }
}

bundle(entry, outFile);
bundle(workerEntry, workerFile);

const managerSource = readFileSync(outFile, 'utf8');
const workerUrl = 'new URL("./x2t.worker.ts", import.meta.url)';
if (!managerSource.includes(workerUrl)) {
  console.error('入口包里没有 x2t worker 地址，无法改到打包后的 worker');
  process.exit(1);
}
writeFileSync(
  outFile,
  managerSource.replaceAll(workerUrl, 'new URL("./x2t.worker.js", import.meta.url)'),
);

let replaced = 0;
for (const name of readdirSync(outDir)) {
  if (!name.endsWith('.js')) continue;
  const file = path.join(outDir, name);
  const source = readFileSync(file, 'utf8');
  if (!source.includes(cdnLogo)) continue;
  writeFileSync(file, source.replaceAll(cdnLogo, localLogo));
  replaced += 1;
}
if (replaced === 0) {
  console.error('打包结果里没有上游 jsDelivr 角标，无法确认已改成本地图标');
  process.exit(1);
}
console.log('office preview bundle ready:', outFile);
