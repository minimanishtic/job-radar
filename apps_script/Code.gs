/**
 * Job Radar: receives the daily job list from GitHub Actions and writes it into this Sheet.
 *
 * Setup (once, ~3 minutes):
 *  1. In the Google Sheet: Extensions > Apps Script. Replace everything with this file. Save.
 *  2. Project Settings (gear) > Script Properties > Add property:  SECRET = <the secret Claude gave you>
 *  3. Deploy > New deployment > type "Web app". Execute as: Me. Who has access: Anyone. Deploy, authorize.
 *  4. Copy the Web app URL and give it to Claude.
 *
 * Tabs it manages: "Daily Jobs" (top picks, newest day on top), "Jobs Backlog", "Radar Log".
 * Your Status / Notes edits are never overwritten: new rows are only ever inserted.
 */

const HEADERS = ['Date', 'Score', 'Role', 'Company', 'Tag', 'Location', 'Family', 'Posted', 'Salary',
                 'Source', 'Link', 'Apply link', 'Also on', 'Why it made the list', 'Status', 'Notes', 'Key'];
const STATUSES = ['New', 'Applied', 'Saved', 'Skipped', 'Not a fit', 'Expired'];
const LOG_HEADERS = ['Date', 'Fetched', 'Today', 'Backlog', 'Apify $', 'Per source', 'Funnel', 'Errors'];

function doPost(e) {
  const lock = LockService.getScriptLock();
  lock.waitLock(30000);
  try {
    const body = JSON.parse(e.postData.contents);
    const secret = PropertiesService.getScriptProperties().getProperty('SECRET');
    if (!secret || body.secret !== secret) return json_({ok: false, error: 'bad secret'});

    const ss = SpreadsheetApp.getActiveSpreadsheet();
    const daily = sheet_(ss, 'Daily Jobs', HEADERS);
    const backlog = sheet_(ss, 'Jobs Backlog', HEADERS);
    const log = sheet_(ss, 'Radar Log', LOG_HEADERS);

    const known = existingKeys_(daily).concat(existingKeys_(backlog));
    const fresh = r => known.indexOf(r.key) === -1;
    const t = insertRows_(daily, body.today.filter(fresh));
    const b = insertRows_(backlog, body.backlog.filter(fresh));

    const L = body.runlog;
    log.insertRowAfter(1);
    log.getRange(2, 1, 1, LOG_HEADERS.length).setFontWeight('normal').setFontColor('#000000').setBackground(null).setValues([[L.date, L.fetched, L.today, L.backlog, L.apify_usd,
                                                          L.per_source, L.funnel, L.errors]]);
    return json_({ok: true, today: t, backlog: b});
  } catch (err) {
    return json_({ok: false, error: String(err)});
  } finally {
    lock.releaseLock();
  }
}

function insertRows_(sh, rows) {
  if (!rows.length) return 0;
  sh.insertRowsAfter(1, rows.length);
  const values = rows.map(r => [
    r.date, r.score, r.title, r.company, r.tag, r.location, r.family, r.posted, r.salary, r.source,
    '=HYPERLINK("' + esc_(r.url) + '","' + esc_(r.link_label) + '")',
    r.apply_url ? '=HYPERLINK("' + esc_(r.apply_url) + '","Apply")' : '',
    r.more_links, r.why, 'New', '', r.key,
  ]);
  const range = sh.getRange(2, 1, rows.length, HEADERS.length);
  range.setValues(values);
  // New rows inherit the header's white-on-navy style; reset it so data is visible.
  range.setFontWeight('normal').setFontColor('#000000').setBackground(null);
  const rule = SpreadsheetApp.newDataValidation().requireValueInList(STATUSES, true).build();
  sh.getRange(2, HEADERS.indexOf('Status') + 1, rows.length, 1).setDataValidation(rule);
  // Colour the location tag so India / Remote / Visa scan at a glance.
  const tagCol = HEADERS.indexOf('Tag') + 1;
  const colours = {'India': '#d9ead3', 'Remote': '#cfe2f3', 'Visa/Relocation': '#fff2cc', 'Abroad-unclear': '#f4cccc'};
  rows.forEach((r, i) => sh.getRange(2 + i, tagCol).setBackground(colours[r.tag] || null));
  return rows.length;
}

function sheet_(ss, name, headers) {
  let sh = ss.getSheetByName(name);
  if (!sh) {
    sh = ss.insertSheet(name);
    sh.getRange(1, 1, 1, headers.length).setValues([headers]).setFontWeight('bold').setBackground('#0f2a3f').setFontColor('#ffffff');
    sh.setFrozenRows(1);
    if (headers === HEADERS) {
      sh.hideColumns(headers.indexOf('Key') + 1);
      sh.setColumnWidth(headers.indexOf('Role') + 1, 280);
      sh.setColumnWidth(headers.indexOf('Why it made the list') + 1, 360);
    }
  }
  return sh;
}

function existingKeys_(sh) {
  const last = sh.getLastRow();
  if (last < 2) return [];
  const col = HEADERS.indexOf('Key') + 1;
  return sh.getRange(2, col, last - 1, 1).getValues().map(r => r[0]);
}

function esc_(s) { return String(s || '').replace(/"/g, '""'); }

function json_(o) {
  return ContentService.createTextOutput(JSON.stringify(o)).setMimeType(ContentService.MimeType.JSON);
}

/** One-off repair: makes rows written before the colour fix visible again. Run once from the editor. */
function fixColours() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  ['Daily Jobs', 'Jobs Backlog', 'Radar Log'].forEach(name => {
    const sh = ss.getSheetByName(name);
    if (!sh || sh.getLastRow() < 2) return;
    sh.getRange(2, 1, sh.getLastRow() - 1, sh.getLastColumn())
      .setFontWeight('normal').setFontColor('#000000').setBackground(null);
  });
}

/** Run this once from the editor (select "authorize" > Run) to grant permissions before deploying. */
function authorize() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  Logger.log('Authorized for: ' + ss.getName());
}
