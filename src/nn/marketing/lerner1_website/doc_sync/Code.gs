/**
 * @OnlyCurrentDoc
 * Push the publication fields from this document to lerner1.com.
 */
const BIO_DOC = '1kq2U5vwydXyI3VSjqKS-c1k9D2DbhbcwPKcHAB9Kgwc';
const BIO_TAB = 't.0';
const SECTION_IDS = {
  'h.woetbrb7ka4h': 'simulation',
  'h.89tkbphqzhy3': 'worlds',
  'h.1wk61zg0zwv': 'studio',
  'h.dxt01waqy2k8': 'connected-play',
  'h.c50tz99y9b2f': 'tools',
  'h.pkfxfc9k4ib7': 'shared-experience',
  'h.vkhni2na6io0': 'work',
  'h.dg4hwn5wm9xj': 'people',
  'h.3evjoerft9v8': 'short',
  'h.q0o3jv5nygry': 'stop',
};
const DISPLAY_ONLY = new Set([
  'Ned Lerner, LinkedIn profile photo',
  'Chuck Yeager, left, with Ned Lerner in 1987.',
  'A Blue Sky Productions billboard beside the track in Car and Driver.',
  '“Even I underestimated them.”',
  'Ned Lerner on the people who built Looking Glass',
  'View the Edward Diego and Ned comparison',
  'Hear the developers identify Ned at 52:17',
  'Sony’s ATF LevelEditor sample.',
]);

function runsOf(paragraph) {
  const runs = (paragraph.elements || []).filter(part => part.textRun).map(part => {
    const {content, textStyle} = part.textRun;
    const result = {text: content};
    if (textStyle && textStyle.link && textStyle.link.url) result.url = textStyle.link.url;
    return result;
  });
  const normalized = [];
  for (const run of runs) {
    const prior = normalized[normalized.length - 1];
    if (prior && prior.url === run.url) prior.text += run.text;
    else normalized.push(run);
  }
  return normalized;
}

function plain(runs) {
  return runs.map(run => run.text).join('').trim();
}

function tableRows(table, columns) {
  const rows = table.tableRows.slice(1).map(row => row.tableCells.map(cell =>
    cell.content.flatMap(block => block.paragraph ? runsOf(block.paragraph) : [])
  ));
  if (rows.length > 100 || rows.some(row => row.length !== columns)) {
    throw new Error('Unexpected biography table format');
  }
  return rows.filter(row => plain(row[0]));
}

function makePublication(document) {
  const tab = document.tabs.find(entry => entry.tabProperties.tabId === BIO_TAB);
  if (!tab) throw new Error('Biography tab was not found');
  const result = {schema: 1, intro: [], chapters: {}, short: [], work: null, people: null};
  let section = 'intro';
  for (const block of tab.documentTab.body.content) {
    const para = block.paragraph;
    if (block.table && (section === 'work' || section === 'people')) {
      if (result[section]) throw new Error('Multiple tables in one publication section');
      result[section] = tableRows(block.table, section === 'work' ? 3 : 2);
    }
    if (!para) continue;
    const runs = runsOf(para);
    const text = plain(runs);
    if (!text || para.paragraphStyle.namedStyleType === 'TITLE' ||
        para.paragraphStyle.namedStyleType === 'SUBTITLE' || DISPLAY_ONLY.has(text)) continue;
    const heading = SECTION_IDS[para.paragraphStyle.headingId];
    if (heading === 'stop') break;
    if (heading) {
      section = heading;
      if (!['work', 'people', 'short'].includes(section)) {
        result.chapters[section] = {title: text, paragraphs: []};
      }
      continue;
    }
    if (section === 'intro' || section === 'short') result[section].push(runs);
    else if (result.chapters[section]) result.chapters[section].paragraphs.push(runs);
  }
  if (!result.intro.length || !result.short.length ||
      Object.keys(result.chapters).length !== 6 || !result.work || !result.people) {
    throw new Error('Required biography sections or tables are missing');
  }
  return result;
}

// Stop, so that the last good version stays live, instead of leaving text out.
function refuse(type, element) {
  const near = element.getText ? element.getText().trim().slice(0, 60) : '';
  throw Error('The site cannot show this, so nothing was published: ' + type + ' near "' + near + '". Use plain paragraphs and ordinary links.');
}

function linkedRuns(paragraph) {
  const elements = [];
  for (let n = 0; n < paragraph.getNumChildren(); ++n) {
    const child = paragraph.getChild(n);
    const type = child.getType();
    const E = DocumentApp.ElementType;
    if ([E.INLINE_IMAGE, E.INLINE_DRAWING, E.HORIZONTAL_RULE, E.PAGE_BREAK].includes(type)) continue;
    if (type !== DocumentApp.ElementType.TEXT) refuse(type, paragraph);
    const text = child.asText();
    const value = text.getText();
    const offsets = text.getTextAttributeIndices();
    offsets.forEach((start, index) => {
      const url = text.getLinkUrl(start);
      elements.push({
        textRun: {
          content: value.slice(start, offsets[index + 1] ?? value.length),
          textStyle: url ? {link: {url}} : {},
        },
      });
    });
  }
  // The REST API fixture and the bound Document service express paragraph breaks differently.
  elements.push({textRun: {content:'\n'}});
  return elements;
}

function boundPublication() {
  const doc = DocumentApp.getActiveDocument();
  if (!doc || doc.getId() !== BIO_DOC) throw new Error('Run this script from the biography document');
  const body = doc.getTab(BIO_TAB).asDocumentTab().getBody();
  const content = [];
  const chapterIds = Object.keys(SECTION_IDS).slice(0, 6);
  const namedSections = {
    'Selected work': 'h.vkhni2na6io0',
    'Colleagues and collaborators': 'h.dg4hwn5wm9xj',
    'Short biography': 'h.3evjoerft9v8',
    'Sources and image credits': 'h.q0o3jv5nygry',
  };
  let chapter = 0;
  let listsStarted = false;
  for (let n = 0; n < body.getNumChildren(); ++n) {
    const item = body.getChild(n);
    const type = item.getType();
    if (type === DocumentApp.ElementType.PARAGRAPH) {
      const para = item.asParagraph();
      const name = String(para.getHeading());
      let headingId;
      if (name === 'HEADING1') {
        const label = para.getText().trim();
        headingId = namedSections[label];
        if (headingId) {
          listsStarted = true;
        } else if (!listsStarted) {
          headingId = chapterIds[chapter++];
          if (!headingId) throw Error('Keep the six main chapter headings in order');
        } else {
          throw Error('Keep the Selected work, Colleagues, Short biography and Sources headings');
        }
      }
      content.push({paragraph: {
        paragraphStyle: {namedStyleType: name, headingId},
        elements: linkedRuns(para),
      }});
      if (headingId === 'h.q0o3jv5nygry') break;
    } else if (type === DocumentApp.ElementType.TABLE) {
      const source = item.asTable();
      const tableRows = [];
      for (let r = 0; r < source.getNumRows(); ++r) {
        const row = source.getRow(r);
        const tableCells = [];
        for (let c = 0; c < row.getNumCells(); ++c) {
          const cell = row.getCell(c);
          const cellContent = [];
          for (let j = 0; j < cell.getNumChildren(); ++j) {
            const part = cell.getChild(j);
            if (part.getType() === DocumentApp.ElementType.PARAGRAPH) {
              cellContent.push({paragraph: {elements: linkedRuns(part.asParagraph())}});
            } else {
              refuse(part.getType(), part);
            }
          }
          tableCells.push({content: cellContent});
        }
        tableRows.push({tableCells});
      }
      content.push({table: {tableRows}});
    } else {
      refuse(type, item);
    }
  }
  if (chapter !== 6 || !content.some(item => item.paragraph?.paragraphStyle.headingId === 'h.q0o3jv5nygry')) {
    throw Error('Biography boundaries could not be found');
  }
  return makePublication({tabs: [{tabProperties: {tabId: BIO_TAB}, documentTab: {body: {content}}}]});
}

function publishBiography() {
  const lock = LockService.getScriptLock();
  if (!lock.tryLock(5000)) return;
  try {
    const properties = PropertiesService.getScriptProperties();
    const key = properties.getProperty('LERNER1_PUBLISH_KEY');
    if (!key) throw Error('The site publish key is not configured');
    const body = JSON.stringify(boundPublication());
    if (body.length > 80000) throw Error('Biography exceeds the publication size limit');
    const digest = Utilities.base64EncodeWebSafe(Utilities.computeDigest(Utilities.DigestAlgorithm.SHA_256, body));
    if (digest === properties.getProperty('LAST_PUBLISHED_SHA')) return;
    const response = UrlFetchApp.fetch('https://www.lerner1.com/_bio_sync', {
      method: 'post',
      contentType: 'application/json',
      headers: {Authorization: 'Bearer ' + key},
      payload: body,
      followRedirects: false,
      muteHttpExceptions: true,
    });
    if (response.getResponseCode() !== 204) {
      throw Error('lerner1.com rejected the biography update with HTTP ' + response.getResponseCode());
    }
    properties.setProperty('LAST_PUBLISHED_SHA', digest);
  } finally {
    lock.releaseLock();
  }
}

function enableBiographySync() {
  publishBiography();
  if (!ScriptApp.getProjectTriggers().some(trigger => trigger.getHandlerFunction() === 'publishBiography')) {
    ScriptApp.newTrigger('publishBiography').timeBased().everyDays(1).atHour(8).inTimezone('America/Los_Angeles').create();
  }
}
