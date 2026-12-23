// The knot exactly as the paper doors hang it, as a picture for the window in the account panel: work/knot.png.
// Needs playwright; PLAYWRIGHT names a folder whose node_modules has it.
import {createRequire} from 'module';
import {readFileSync} from 'fs';
const {chromium} = createRequire(process.env.PLAYWRIGHT ? process.env.PLAYWRIGHT + '/' : import.meta.url)('playwright');
const at = path => new URL(path, import.meta.url).pathname;
const doors = readFileSync(at('../../templates/doors.html'), 'utf8');
const knot = doors.slice(doors.indexOf('<div class="knot">'), doors.lastIndexOf('</div>'));
const browser = await chromium.launch();
try {
  const page = await browser.newPage({viewport: {width: 220, height: 250}, deviceScaleFactor: 2});
  await page.setContent('<style>body{margin:0;background:none}.knot{position:relative;width:220px;height:250px}.knot svg{position:absolute;inset:0;width:100%;height:100%}</style>' + knot);
  await page.screenshot({path: at('work/knot.png'), omitBackground: true});
} finally {
  await browser.close();
}
