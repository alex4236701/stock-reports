/**
 * 早晚美股摘要 - Google Apps Script 唯讀 JSON API
 *
 * 功能：讀取指定 Google 雲端硬碟資料夾（美股每日摘要）裡最新 N 份 Google 文件，
 * 保留標題、分隔線、粗體與新聞超連結，輸出成 JSON 供投資研究儀表板即時顯示。
 *
 * 部署方式：
 * 1. 到 https://script.google.com 新增專案，貼上全部程式碼並儲存。
 * 2. 右上角「部署」→「新增部署作業」→ 類型選「網頁應用程式」。
 * 3. 執行身分選「我」，誰可以存取選「所有人」。
 * 4. 點「部署」並完成授權，複製產生的「網頁應用程式網址」（結尾是 /exec）。
 */

const FOLDER_ID = '1rj2yxxNkLHjDQ7iTXV1thM7ODdtk5GsV';
const DEFAULT_LIMIT = 28; // 預設回傳最新 28 份（約 14 天早晚兩輪）
const CACHE_TTL_SEC = 300; // 快取 5 分鐘，按「更新摘要」帶 nocache=1 會跳過快取

function doGet(e) {
  const params = (e && e.parameter) ? e.parameter : {};
  const limit = Math.min(Math.max(parseInt(params.limit || DEFAULT_LIMIT, 10) || DEFAULT_LIMIT, 1), 60);
  const nocache = params.nocache === '1' || params.nocache === 'true';
  const cache = CacheService.getScriptCache();
  const cacheKey = 'us_digest_v1_' + limit;

  if (!nocache) {
    const cached = cache.get(cacheKey);
    if (cached) {
      return ContentService.createTextOutput(cached).setMimeType(ContentService.MimeType.JSON);
    }
  }

  const folder = DriveApp.getFolderById(FOLDER_ID);
  const filesIter = folder.getFilesByType(MimeType.GOOGLE_DOCS);
  const rawList = [];

  while (filesIter.hasNext()) {
    const f = filesIter.next();
    const name = f.getName();
    if (name.indexOf('美股摘要') === -1) continue;

    const m = name.match(/美股摘要_(\d{4}-\d{2}-\d{2})_(早上|晚上)/);
    const dateStr = m ? m[1] : '';
    const slotZh = m ? m[2] : (name.indexOf('早') !== -1 ? '早上' : (name.indexOf('晚') !== -1 ? '晚上' : ''));
    const slotCode = slotZh === '早上' ? 'AM' : (slotZh === '晚上' ? 'PM' : '');
    const modifiedIso = f.getLastUpdated().toISOString();

    rawList.push({
      file: f,
      id: f.getId(),
      name: name,
      title: (dateStr && slotZh) ? (dateStr + ' ' + slotZh + '｜美股市場每日摘要') : name,
      date: dateStr,
      slot: slotZh,
      slot_code: slotCode,
      time: dateStr ? (dateStr + ' ' + (slotCode === 'PM' ? '21:30' : '08:30')) : modifiedIso.slice(0, 16).replace('T', ' '),
      modified: modifiedIso,
      url: 'https://docs.google.com/document/d/' + f.getId() + '/edit'
    });
  }

  rawList.sort(function(a, b) {
    if (a.date !== b.date) return b.date.localeCompare(a.date);
    const sa = a.slot_code === 'PM' ? 1 : 0;
    const sb = b.slot_code === 'PM' ? 1 : 0;
    if (sa !== sb) return sb - sa;
    return b.modified.localeCompare(a.modified);
  });

  const picked = rawList.slice(0, limit);
  const items = picked.map(function(entry) {
    let body = '';
    try {
      body = docToMarkdown_(entry.id);
    } catch (err) {
      body = '（讀取文件失敗：' + err.message + '）';
    }
    return {
      id: entry.id,
      name: entry.name,
      title: entry.title,
      date: entry.date,
      slot: entry.slot,
      slot_code: entry.slot_code,
      time: entry.time,
      modified: entry.modified,
      url: entry.url,
      body: body
    };
  });

  const payload = JSON.stringify({
    updated_at: Utilities.formatDate(new Date(), 'Asia/Taipei', "yyyy-MM-dd'T'HH:mm:ss'+08:00'"),
    folder_id: FOLDER_ID,
    count: items.length,
    items: items
  });

  // CacheService 單筆上限約 100KB，超過就略過快取不報錯
  if (payload.length < 95000) {
    try {
      cache.put(cacheKey, payload, CACHE_TTL_SEC);
    } catch (err) {}
  }

  return ContentService.createTextOutput(payload).setMimeType(ContentService.MimeType.JSON);
}

/**
 * 將 Google 文件內容轉成精簡 Markdown（保留標題、分隔線、清單、粗體與超連結）
 */
function docToMarkdown_(docId) {
  const doc = DocumentApp.openById(docId);
  const body = doc.getBody();
  const num = body.getNumChildren();
  const lines = [];

  for (let i = 0; i < num; i++) {
    const child = body.getChild(i);
    const type = child.getType();

    if (type === DocumentApp.ElementType.HORIZONTAL_RULE) {
      lines.push('---');
      continue;
    }

    if (type === DocumentApp.ElementType.PARAGRAPH) {
      const p = child.asParagraph();
      const text = paragraphToMd_(p).trim();
      if (!text) continue;
      const heading = p.getHeading();
      if (heading === DocumentApp.ParagraphHeading.HEADING1 || heading === DocumentApp.ParagraphHeading.TITLE) {
        lines.push('# ' + text.replace(/\*\*/g, ''));
      } else if (heading === DocumentApp.ParagraphHeading.HEADING2 || heading === DocumentApp.ParagraphHeading.SUBTITLE) {
        lines.push('## ' + text.replace(/\*\*/g, ''));
      } else if (heading === DocumentApp.ParagraphHeading.HEADING3 || heading === DocumentApp.ParagraphHeading.HEADING4) {
        lines.push('### ' + text.replace(/\*\*/g, ''));
      } else {
        lines.push(text);
      }
      continue;
    }

    if (type === DocumentApp.ElementType.LIST_ITEM) {
      const li = child.asListItem();
      const text = paragraphToMd_(li).trim();
      if (text) lines.push('- ' + text);
      continue;
    }

    if (type === DocumentApp.ElementType.TABLE) {
      const tbl = child.asTable();
      for (let r = 0; r < tbl.getNumRows(); r++) {
        const row = tbl.getRow(r);
        const cells = [];
        for (let c = 0; c < row.getNumCells(); c++) {
          cells.push(row.getCell(c).getText().replace(/\s+/g, ' ').trim());
        }
        if (cells.join('')) lines.push('- ' + cells.join(' ｜ '));
      }
    }
  }

  return lines.join('\n\n');
}

function paragraphToMd_(elem) {
  const num = elem.getNumChildren();
  let out = '';
  for (let i = 0; i < num; i++) {
    const child = elem.getChild(i);
    if (child.getType() === DocumentApp.ElementType.HORIZONTAL_RULE) {
      out += '\n---\n';
      continue;
    }
    if (child.getType() !== DocumentApp.ElementType.TEXT) continue;
    const textElem = child.asText();
    const raw = textElem.getText();
    if (!raw) continue;

    const indices = textElem.getTextAttributeIndices();
    for (let j = 0; j < indices.length; j++) {
      const start = indices[j];
      const end = (j + 1 < indices.length) ? indices[j + 1] : raw.length;
      const seg = raw.slice(start, end);
      if (!seg) continue;

      const url = textElem.getLinkUrl(start);
      const isBold = textElem.isBold(start) === true;

      if (url) {
        out += '[' + seg + '](' + url + ')';
      } else if (isBold && seg.trim()) {
        const lead = seg.match(/^\s*/)[0];
        const trail = seg.match(/\s*$/)[0];
        out += lead + '**' + seg.trim() + '**' + trail;
      } else {
        out += seg;
      }
    }
  }
  return out;
}
