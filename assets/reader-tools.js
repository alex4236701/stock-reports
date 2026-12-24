/* Stock Reports Reader Tools: Highlights, Notes, GitHub Gist Sync & Claude AI Drawer */
(function () {
  'use strict';

  const CTX = window.__REPORT_CTX__ || {
    ticker: typeof window.TICKER === 'string' ? window.TICKER : 'UNKNOWN',
    companyName: '',
    subtitle: '',
    reportDate: ''
  };
  const TICKER = CTX.ticker;

  const LS_NOTES_KEY = 'stock_reader_notes_v1_' + TICKER;
  const LS_SETTINGS_KEY = 'stock_reader_settings_v1';
  const GIST_FILENAME = 'stock-reports-notes-v1.json';
  const GIST_DESC = 'Stock Reports 閱讀筆記與重點同步（自動建立，私密）';

  const COLOR_LABELS = {
    yellow: '重點',
    green: '利多／機會',
    red: '風險／警訊',
    blue: '疑問／AI解釋'
  };

  let notes = []; // [{id, tabId, sectionId, quote, prefix, suffix, color, note, createdAt, updatedAt, deletedAt?}]
  let settings = loadSettings();
  let pendingSel = null;
  let activeHlId = null;
  let activeModalNoteId = null;
  let activeColorFilter = 'ALL';
  let syncTimer = null;
  let syncStateText = '';

  // Claude AI conversation state
  let aiContextQuote = '';
  let aiContextNoteId = null;
  let aiContextExistingNote = '';
  let lastModalSelection = '';
  let aiMessages = []; // [{role:'user'|'assistant', content:'...'}]
  let aiStreaming = false;
  let aiAbortCtrl = null;

  /* ---------- Utilities ---------- */
  function escapeHtml(str) {
    return String(str || '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function formatInlineMd(s) {
    return s
      .replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>')
      .replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
      .replace(/`([^`]+)`/g, '<code>$1</code>');
  }

  function renderSimpleMarkdown(md) {
    const safe = escapeHtml(md);
    const lines = safe.split(/\r?\n/);
    let html = '';
    let inList = false;
    let tableRows = [];

    function flushTable() {
      if (!tableRows.length) return;
      const bodyRows = tableRows.filter(r => !/^\|?[\s:-]+(\|[\s:-]+)+\|?$/.test(r));
      if (bodyRows.length) {
        html += '<div class="rt-table-wrap"><table class="rt-table">';
        bodyRows.forEach((row, idx) => {
          const cells = row.replace(/^\|/, '').replace(/\|$/, '').split('|').map(c => c.trim());
          const tag = idx === 0 ? 'th' : 'td';
          html += '<tr>' + cells.map(c => `<${tag}>${formatInlineMd(c)}</${tag}>`).join('') + '</tr>';
        });
        html += '</table></div>';
      }
      tableRows = [];
    }

    for (let i = 0; i < lines.length; i++) {
      const raw = lines[i].trim();
      if (!raw) {
        if (inList) { html += '</ul>'; inList = false; }
        flushTable();
        continue;
      }
      if (raw.startsWith('|') && raw.endsWith('|') && raw.includes('|', 1)) {
        if (inList) { html += '</ul>'; inList = false; }
        tableRows.push(raw);
        continue;
      }
      flushTable();
      const line = formatInlineMd(raw);
      if (/^[-*•]\s+/.test(line) || /^\d+\.\s+/.test(line)) {
        if (!inList) { html += '<ul>'; inList = true; }
        html += '<li>' + line.replace(/^([-*•]|\d+\.)\s+/, '') + '</li>';
      } else if (/^#{1,4}\s+/.test(line)) {
        if (inList) { html += '</ul>'; inList = false; }
        html += '<h4 class="rt-md-h">' + line.replace(/^#{1,4}\s+/, '') + '</h4>';
      } else {
        if (inList) { html += '</ul>'; inList = false; }
        html += '<p>' + line + '</p>';
      }
    }
    if (inList) html += '</ul>';
    flushTable();
    return html || '<p>…</p>';
  }

  function uid() {
    return 'n_' + Date.now().toString(36) + '_' + Math.random().toString(36).slice(2, 7);
  }

  function fmtTime(iso) {
    if (!iso) return '';
    try {
      const d = new Date(iso);
      const pad = n => String(n).padStart(2, '0');
      return `${d.getMonth() + 1}/${d.getDate()} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
    } catch { return ''; }
  }

  let toastTimer = null;
  function showToast(msg, actionOpts = null) {
    const el = document.getElementById('rtToast');
    if (!el) return;
    el.innerHTML = '';
    const span = document.createElement('span');
    span.textContent = msg;
    el.appendChild(span);
    if (actionOpts && actionOpts.label && typeof actionOpts.onClick === 'function') {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'rt-toast-action';
      btn.textContent = actionOpts.label;
      btn.addEventListener('click', () => {
        clearTimeout(toastTimer);
        el.classList.remove('open');
        actionOpts.onClick();
      });
      el.appendChild(btn);
    }
    el.classList.add('open');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.remove('open'), actionOpts ? 4500 : 2600);
  }

  function loadSettings() {
    const defaults = {
      claudeApiKey: '',
      claudeModel: 'claude-sonnet-5-6',
      claudeCustomModel: '',
      claudeWebSearch: true,
      gistToken: '',
      gistId: '',
      lastSyncAt: ''
    };
    try {
      const raw = localStorage.getItem(LS_SETTINGS_KEY);
      if (!raw) return defaults;
      return Object.assign(defaults, JSON.parse(raw));
    } catch { return defaults; }
  }

  function saveSettings(next) {
    settings = Object.assign(settings, next);
    try {
      localStorage.setItem(LS_SETTINGS_KEY, JSON.stringify(settings));
    } catch {}
    updateSyncStatusUI();
  }

  function loadNotesLocal() {
    try {
      const raw = localStorage.getItem(LS_NOTES_KEY);
      notes = raw ? JSON.parse(raw) : [];
      if (!Array.isArray(notes)) notes = [];
    } catch {
      notes = [];
    }
  }

  function saveNotesLocal(triggerSync = true) {
    try {
      localStorage.setItem(LS_NOTES_KEY, JSON.stringify(notes));
    } catch {}
    updateNotesBadge();
    if (triggerSync && settings.gistToken) {
      scheduleGistSync();
    }
  }

  function activeNotes() {
    return notes.filter(n => !n.deletedAt);
  }

  function getActiveModel() {
    return (settings.claudeCustomModel || '').trim() || settings.claudeModel || 'claude-sonnet-5-6';
  }

  /* ---------- UI Injection ---------- */
  function injectUI() {
    const html = `
      <!-- Bottom Selection Action Bar -->
      <div id="rtSelBar" class="rt-selbar" role="toolbar" aria-label="段落標記與提問工具">
        <span id="rtSelPreview" class="rt-selbar-preview"></span>
        <div class="rt-color-group" title="畫上螢光筆">
          <button class="rt-color-btn" data-color="yellow" title="黃色：重點"></button>
          <button class="rt-color-btn" data-color="green" title="綠色：利多／機會"></button>
          <button class="rt-color-btn" data-color="red" title="紅色：風險／警訊"></button>
          <button class="rt-color-btn" data-color="blue" title="藍色：疑問"></button>
        </div>
        <button id="rtBtnAddNote" class="rt-bar-btn" type="button">📝 筆記</button>
        <button id="rtBtnAskAi" class="rt-bar-btn primary" type="button">🤖 問 Claude</button>
        <button id="rtBtnCopyPrompt" class="rt-bar-btn" type="button" title="複製白話提問詞到剪貼簿">📋 複製問</button>
        <button id="rtBtnCloseBar" class="rt-bar-close" type="button" title="關閉">✕</button>
      </div>

      <!-- Bottom Existing Highlight Action Bar (for highlights without notes) -->
      <div id="rtHlBar" class="rt-selbar" role="toolbar" aria-label="已劃記段落操作工具">
        <span id="rtHlPreview" class="rt-selbar-preview"></span>
        <div class="rt-color-group" title="切換螢光筆顏色">
          <button class="rt-color-btn" data-color="yellow" title="黃色：重點"></button>
          <button class="rt-color-btn" data-color="green" title="綠色：利多／機會"></button>
          <button class="rt-color-btn" data-color="red" title="紅色：風險／警訊"></button>
          <button class="rt-color-btn" data-color="blue" title="藍色：疑問"></button>
        </div>
        <button id="rtBtnHlNote" class="rt-bar-btn" type="button">📝 寫筆記</button>
        <button id="rtBtnHlAsk" class="rt-bar-btn primary" type="button">🤖 問 Claude</button>
        <button id="rtBtnHlDelete" class="rt-bar-btn danger" type="button">🗑️ 取消劃記</button>
        <button id="rtBtnCloseHlBar" class="rt-bar-close" type="button" title="關閉">✕</button>
      </div>

      <!-- Centered Reading Modal for Highlight Notes -->
      <div id="rtNoteModal" class="rt-note-modal" role="dialog" aria-modal="true" aria-label="筆記閱讀視窗">
        <div class="rt-nm-head">
          <div class="rt-nm-meta">
            <span id="rtNmDot" class="rt-nm-dot" data-color="yellow"></span>
            <span id="rtNmLabel">重點</span>
            <span id="rtNmTime" class="rt-nm-time"></span>
          </div>
          <div class="rt-nm-head-actions">
            <button id="rtBtnNmToggleEdit" class="rt-mini-btn" type="button">✏️ 編輯</button>
            <button id="rtBtnNmDrawer" class="rt-mini-btn" type="button" title="在右側筆記列表開啟">↗ 全部筆記</button>
            <button id="rtBtnCloseNoteModal" class="rt-bar-close" type="button" title="關閉">✕</button>
          </div>
        </div>
        <div class="rt-nm-quote-wrap" id="rtNmQuoteWrap" title="點擊展開或收合劃記原文">
          <div id="rtNmQuote" class="rt-nm-quote"></div>
        </div>
        <div class="rt-nm-body">
          <div id="rtNmView" class="rt-nm-view"></div>
          <textarea id="rtNmEdit" class="rt-nm-edit" placeholder="寫下你的想法、疑問或重點備註（支援 Markdown 排版，自動儲存）…"></textarea>
        </div>
        <div class="rt-nm-foot">
          <div class="rt-color-group" title="切換螢光筆顏色">
            <button class="rt-color-btn" data-color="yellow" title="黃色：重點"></button>
            <button class="rt-color-btn" data-color="green" title="綠色：利多／機會"></button>
            <button class="rt-color-btn" data-color="red" title="紅色：風險／警訊"></button>
            <button class="rt-color-btn" data-color="blue" title="藍色：疑問"></button>
          </div>
          <div class="rt-nm-foot-actions">
            <button id="rtBtnNmAsk" class="rt-bar-btn primary" type="button">🤖 問 Claude</button>
            <button id="rtBtnNmDelete" class="rt-bar-btn danger" type="button">🗑️ 取消劃記</button>
          </div>
        </div>
      </div>

      <!-- Backdrop -->
      <div id="rtBackdrop" class="rt-backdrop"></div>

      <!-- Right Side Drawer -->
      <aside id="rtDrawer" class="rt-drawer" aria-label="閱讀筆記與 AI 助教">
        <div class="rt-drawer-head">
          <div class="rt-drawer-tabs">
            <button id="rtTabNotes" class="rt-dtab active" type="button">📝 筆記 (<span id="rtDrawerCount">0</span>)</button>
            <button id="rtTabAi" class="rt-dtab" type="button">🤖 問 Claude</button>
          </div>
          <div class="rt-drawer-actions">
            <button id="rtBtnOpenSettings" class="rt-icon-btn" type="button" title="AI 與跨裝置同步設定">⚙️ 設定</button>
            <button id="rtBtnCloseDrawer" class="rt-icon-btn" type="button" title="關閉面板">✕</button>
          </div>
        </div>

        <div class="rt-drawer-body">
          <!-- Notes Pane -->
          <div id="rtPaneNotes" class="rt-pane active">
            <div class="rt-sync-strip">
              <span id="rtSyncStatus">僅存於本裝置瀏覽器</span>
              <div style="display:flex;gap:5px;">
                <button id="rtBtnSyncNow" class="rt-mini-btn" type="button">☁️ 同步</button>
                <button id="rtBtnExport" class="rt-mini-btn" type="button" title="匯出本檔股票筆記 JSON">匯出</button>
                <button id="rtBtnImport" class="rt-mini-btn" type="button" title="匯入筆記 JSON">匯入</button>
                <input id="rtImportFile" type="file" accept="application/json" style="display:none" />
              </div>
            </div>
            <div class="rt-filter-row">
              <div class="rt-chip-group" id="rtColorFilters">
                <button class="rt-chip active" data-filter="ALL" type="button">全部</button>
                <button class="rt-chip" data-filter="yellow" type="button">🟡 重點</button>
                <button class="rt-chip" data-filter="green" type="button">🟢 利多</button>
                <button class="rt-chip" data-filter="red" type="button">🔴 風險</button>
                <button class="rt-chip" data-filter="blue" type="button">🔵 疑問</button>
              </div>
            </div>
            <div id="rtNoteList" class="rt-note-list"></div>
          </div>

          <!-- Claude AI Pane -->
          <div id="rtPaneAi" class="rt-pane">
            <div class="rt-sync-strip">
              <span>目前模型：<strong id="rtAiModelLabel"></strong></span>
              <div style="display:flex;gap:5px;flex-wrap:wrap;">
                <button id="rtBtnAiWebSearch" class="rt-mini-btn active" type="button" title="開啟後 Claude 可自動聯網搜尋最新新聞與資訊（單次最多 5 次搜尋）">🌐 聯網：開</button>
                <button id="rtBtnAiClear" class="rt-mini-btn" type="button">清空對話</button>
                <button id="rtBtnAiCopy" class="rt-mini-btn" type="button">📋 複製提問</button>
              </div>
            </div>
            <div id="rtAiQuoteBox" class="rt-ai-quote-box" style="display:none">
              <div class="rt-ai-quote-label">選取的原文段落</div>
              <div id="rtAiQuoteText"></div>
            </div>
            <div id="rtAiMessages" class="rt-ai-messages"></div>
            <div id="rtAiQuick" class="rt-ai-quick" style="display:none">
              <button class="rt-mini-btn" data-q="請用台灣白話幫我解釋這段內容，有專有名詞請一起翻譯，並說明對投資人是好消息、壞消息還是風險提醒。" type="button">✨ 一鍵白話解釋</button>
              <button class="rt-mini-btn" data-q="可以舉一個日常生活中的白話比喻來解釋這段嗎？" type="button">💡 舉生活比喻</button>
              <button class="rt-mini-btn" data-q="這段對投資這家公司來說，偏向好消息還是壞消息？為什麼？" type="button">⚖️ 利多還是利空？</button>
              <button id="rtBtnSaveAiToNote" class="rt-mini-btn" type="button">📌 存進這段筆記</button>
            </div>
            <form id="rtAiForm" class="rt-ai-input-row">
              <input id="rtAiInput" class="rt-ai-input" type="text" placeholder="針對上面選取的段落輸入你的問題…" autocomplete="off" />
              <button id="rtAiSendBtn" class="rt-bar-btn primary" type="submit">送出</button>
            </form>
          </div>
        </div>
      </aside>

      <!-- Settings Modal -->
      <div id="rtModal" class="rt-modal" role="dialog" aria-modal="true" aria-label="AI 與跨裝置同步設定">
        <h3>
          <span>⚙️ AI 助教與跨裝置同步設定</span>
          <button id="rtBtnCloseModal" class="rt-bar-close" type="button">✕</button>
        </h3>

        <div class="rt-set-sec">
          <div class="rt-set-title">1. Claude API 設定（原地白話問答）</div>
          <div class="rt-set-desc">
            金鑰<strong>只會存在這台裝置的瀏覽器內</strong>，絕不會上傳到 GitHub。請勿在公用電腦填入，並建議在 Anthropic Console 設定每月花費上限。
          </div>
          <div class="rt-field">
            <label for="rtSetClaudeKey">Anthropic API Key（sk-ant-...）</label>
            <div class="rt-secret-row">
              <input id="rtSetClaudeKey" type="password" placeholder="sk-ant-api03-..." autocomplete="off" />
              <button class="rt-secret-btn" type="button" data-toggle-vis="rtSetClaudeKey" title="顯示或隱藏金鑰">👁️ 顯示</button>
              <button class="rt-secret-btn" type="button" data-copy-input="rtSetClaudeKey" title="複製金鑰">📋 複製</button>
            </div>
          </div>
          <div class="rt-field">
            <label for="rtSetClaudeModel">Claude 模型</label>
            <select id="rtSetClaudeModel">
              <option value="claude-sonnet-5-6">Claude Sonnet 5.6（推薦・最新主力，速度與白話講解最佳平衡）</option>
              <option value="claude-sonnet-5-5">Claude Sonnet 5.5（上一代）</option>
              <option value="claude-haiku-5-5">Claude Haiku 5.5（最快・費用最省）</option>
              <option value="claude-opus-5-5">Claude Opus 5.5（旗艦深度推理・費用較高）</option>
              <option value="claude-sonnet-4-5">Claude Sonnet 4.5（舊版）</option>
            </select>
          </div>
          <div class="rt-field">
            <label for="rtSetClaudeCustom">自訂模型 ID（選填，留空則使用上方選項）</label>
            <input id="rtSetClaudeCustom" type="text" placeholder="例如：claude-fable-5-2" autocomplete="off" />
          </div>
          <div style="display:flex;gap:8px;align-items:center;">
            <button id="rtBtnTestClaude" class="rt-bar-btn" type="button">🔌 測試 Claude 連線</button>
            <span id="rtClaudeTestStatus" class="rt-set-status" style="margin:0;"></span>
          </div>
        </div>

        <div class="rt-set-sec">
          <div class="rt-set-title">2. GitHub 私密 Gist 同步（電腦 ↔ 平板共用筆記）</div>
          <div class="rt-set-desc">
            只要在 GitHub 產生一把<strong>只勾選 gist 權限</strong>的 Personal Access Token，電腦和平板各貼一次，就會自動找到同一個私密筆記檔同步（免填 Gist ID）。
          </div>
          <div class="rt-field">
            <label for="rtSetGistToken">GitHub Token（僅需 gist 權限）</label>
            <div class="rt-secret-row">
              <input id="rtSetGistToken" type="password" placeholder="ghp_... 或 github_pat_..." autocomplete="off" />
              <button class="rt-secret-btn" type="button" data-toggle-vis="rtSetGistToken" title="顯示或隱藏 Token">👁️ 顯示</button>
              <button class="rt-secret-btn" type="button" data-copy-input="rtSetGistToken" title="複製 Token">📋 複製</button>
            </div>
          </div>
          <div class="rt-field">
            <label for="rtSetGistId">私密 Gist ID（留空會自動尋找或建立）</label>
            <div class="rt-secret-row">
              <input id="rtSetGistId" type="text" placeholder="留空按同步即自動建立／綁定" autocomplete="off" />
              <button class="rt-secret-btn" type="button" data-copy-input="rtSetGistId" title="複製 Gist ID">📋 複製</button>
            </div>
          </div>
          <div style="display:flex;gap:8px;align-items:center;">
            <button id="rtBtnModalSync" class="rt-bar-btn" type="button">☁️ 立即建立／同步</button>
            <span id="rtGistTestStatus" class="rt-set-status" style="margin:0;"></span>
          </div>
        </div>

        <div style="display:flex;justify-content:flex-end;gap:8px;">
          <button id="rtBtnSaveSettings" class="rt-bar-btn primary" type="button">儲存設定</button>
        </div>
      </div>

      <div id="rtToast" class="rt-toast"></div>
    `;
    const wrap = document.createElement('div');
    wrap.id = 'rtRoot';
    wrap.innerHTML = html;
    document.body.appendChild(wrap);
  }

  /* ---------- Text Selection & Bottom Action Bar ---------- */
  function isInsideReportContent(node) {
    if (!node) return false;
    const el = node.nodeType === 3 ? node.parentElement : node;
    if (!el) return false;
    if (el.closest('#rtRoot, header.topbar, input, textarea, select, button')) return false;
    return !!el.closest('.main-wrap');
  }

  function captureSelection() {
    const sel = window.getSelection();
    if (!sel || sel.isCollapsed || sel.rangeCount === 0) {
      hideSelBar();
      return;
    }
    const range = sel.getRangeAt(0);
    if (!isInsideReportContent(range.commonAncestorContainer)) {
      hideSelBar();
      return;
    }
    const rawText = sel.toString().replace(/\s+/g, ' ').trim();
    if (rawText.length < 2) {
      hideSelBar();
      return;
    }

    const anchorEl = range.startContainer.nodeType === 3
      ? range.startContainer.parentElement
      : range.startContainer;
    const tabPanel = anchorEl.closest('.tab-panel');
    const article = anchorEl.closest('article[id]');
    const container = article || tabPanel || document.querySelector('.main-wrap');

    // Compute prefix & suffix inside container for reliable re-anchoring
    let prefix = '';
    let suffix = '';
    try {
      const fullText = getContainerPlainText(container);
      const exactQuote = sel.toString();
      // Compute exact char offsets from start of container
      const preRange = document.createRange();
      preRange.selectNodeContents(container);
      preRange.setEnd(range.startContainer, range.startOffset);
      const startIdx = preRange.toString().length;
      const postRange = document.createRange();
      postRange.selectNodeContents(container);
      postRange.setEnd(range.endContainer, range.endOffset);
      const endIdx = postRange.toString().length;
      prefix = fullText.slice(Math.max(0, startIdx - 24), startIdx);
      suffix = fullText.slice(endIdx, endIdx + 24);
    } catch {}

    pendingSel = {
      quote: sel.toString().trim(),
      prefix,
      suffix,
      tabId: tabPanel ? tabPanel.id : '',
      sectionId: article ? article.id : ''
    };

    const preview = document.getElementById('rtSelPreview');
    if (preview) {
      preview.textContent = '「' + (rawText.length > 18 ? rawText.slice(0, 18) + '…' : rawText) + '」';
    }
    hideHlBar();
    document.getElementById('rtSelBar').classList.add('open');
  }

  function hideSelBar() {
    const bar = document.getElementById('rtSelBar');
    if (bar) bar.classList.remove('open');
  }

  function openHlBar(id) {
    const item = notes.find(n => n.id === id && !n.deletedAt);
    if (!item) return;
    hideSelBar();
    activeHlId = id;
    const bar = document.getElementById('rtHlBar');
    if (!bar) return;
    const preview = document.getElementById('rtHlPreview');
    const cleanQuote = (item.quote || '').replace(/\s+/g, ' ').trim();
    if (preview) {
      preview.textContent = '「' + (cleanQuote.length > 18 ? cleanQuote.slice(0, 18) + '…' : cleanQuote) + '」';
    }
    bar.querySelectorAll('.rt-color-btn').forEach(btn => {
      btn.classList.toggle('active', btn.dataset.color === (item.color || 'yellow'));
    });
    const noteBtn = document.getElementById('rtBtnHlNote');
    if (noteBtn) {
      noteBtn.textContent = (item.note && item.note.trim()) ? '📝 看筆記' : '📝 寫筆記';
    }
    bar.classList.add('open');
  }

  function hideHlBar() {
    activeHlId = null;
    const bar = document.getElementById('rtHlBar');
    if (bar) bar.classList.remove('open');
  }

  function syncBackdrop() {
    const anyOpen = ['rtDrawer', 'rtModal', 'rtNoteModal'].some(id => {
      const el = document.getElementById(id);
      return el && el.classList.contains('open');
    });
    const bd = document.getElementById('rtBackdrop');
    if (bd) bd.classList.toggle('open', anyOpen);
  }

  function setNoteModalEditing(isEditing) {
    const modal = document.getElementById('rtNoteModal');
    const toggleBtn = document.getElementById('rtBtnNmToggleEdit');
    const editEl = document.getElementById('rtNmEdit');
    const viewEl = document.getElementById('rtNmView');
    if (!modal) return;
    modal.classList.toggle('editing', isEditing);
    if (toggleBtn) toggleBtn.textContent = isEditing ? '👀 閱讀排版' : '✏️ 編輯';
    if (isEditing) {
      if (editEl) setTimeout(() => editEl.focus(), 60);
    } else if (viewEl && editEl) {
      const txt = editEl.value.trim();
      viewEl.innerHTML = txt
        ? renderSimpleMarkdown(txt)
        : '<p style="color:var(--text-muted)">尚未填寫筆記內容，點右上角「✏️ 編輯」即可輸入。</p>';
    }
  }

  function openNoteModal(id, startEditing = false) {
    const item = notes.find(n => n.id === id && !n.deletedAt);
    if (!item) return;
    hideSelBar();
    hideHlBar();
    activeModalNoteId = id;

    const modal = document.getElementById('rtNoteModal');
    if (!modal) return;
    const color = item.color || 'yellow';
    modal.dataset.color = color;
    const dot = document.getElementById('rtNmDot');
    const lbl = document.getElementById('rtNmLabel');
    const tm = document.getElementById('rtNmTime');
    const quoteEl = document.getElementById('rtNmQuote');
    const viewEl = document.getElementById('rtNmView');
    const editEl = document.getElementById('rtNmEdit');

    if (dot) dot.dataset.color = color;
    if (lbl) lbl.textContent = COLOR_LABELS[color] || '重點';
    if (tm) tm.textContent = fmtTime(item.updatedAt || item.createdAt);
    if (quoteEl) {
      quoteEl.classList.remove('expanded');
      quoteEl.textContent = '原文：「' + (item.quote || '').replace(/\s+/g, ' ').trim() + '」';
    }
    if (editEl) editEl.value = item.note || '';
    if (viewEl) {
      const txt = (item.note || '').trim();
      viewEl.innerHTML = txt
        ? renderSimpleMarkdown(txt)
        : '<p style="color:var(--text-muted)">尚未填寫筆記內容，點右上角「✏️ 編輯」即可輸入。</p>';
    }
    modal.querySelectorAll('.rt-color-btn').forEach(btn => {
      btn.classList.toggle('active', btn.dataset.color === color);
    });

    setNoteModalEditing(startEditing);
    modal.classList.add('open');
    syncBackdrop();
  }

  function closeNoteModal() {
    activeModalNoteId = null;
    lastModalSelection = '';
    const modal = document.getElementById('rtNoteModal');
    if (modal) modal.classList.remove('open');
    syncBackdrop();
  }

  function clearBrowserSelection() {
    try {
      const sel = window.getSelection();
      if (sel) sel.removeAllRanges();
    } catch {}
    hideSelBar();
  }

  /* ---------- Highlight Rendering Engine ---------- */
  function getContainerPlainText(container) {
    const walker = document.createTreeWalker(container, NodeFilter.SHOW_TEXT, {
      acceptNode(node) {
        if (!node.parentElement) return NodeFilter.FILTER_REJECT;
        if (node.parentElement.closest('script, style, .rt-ignore')) return NodeFilter.FILTER_REJECT;
        return NodeFilter.FILTER_ACCEPT;
      }
    });
    let out = '';
    let n;
    while ((n = walker.nextNode())) out += n.nodeValue;
    return out;
  }

  function unwrapAllHighlights() {
    document.querySelectorAll('mark.rt-hl').forEach(mark => {
      const parent = mark.parentNode;
      if (!parent) return;
      while (mark.firstChild) parent.insertBefore(mark.firstChild, mark);
      parent.removeChild(mark);
      parent.normalize();
    });
  }

  function findQuoteOffset(fullText, note) {
    const q = note.quote;
    if (!q) return -1;
    // 1. Exact prefix + quote + suffix
    if (note.prefix || note.suffix) {
      const combo = (note.prefix || '') + q + (note.suffix || '');
      const idx = fullText.indexOf(combo);
      if (idx !== -1) return idx + (note.prefix || '').length;
    }
    // 2. Prefix + quote
    if (note.prefix) {
      const idx = fullText.indexOf(note.prefix + q);
      if (idx !== -1) return idx + note.prefix.length;
    }
    // 3. Quote + suffix
    if (note.suffix) {
      const idx = fullText.indexOf(q + note.suffix);
      if (idx !== -1) return idx;
    }
    // 4. Direct quote fallback
    return fullText.indexOf(q);
  }

  function stripWsWithMap(str) {
    let compact = '';
    const map = [];
    for (let i = 0; i < str.length; i++) {
      if (!/\s/.test(str[i])) {
        compact += str[i];
        map.push(i);
      }
    }
    return { compact, map };
  }

  function findQuoteRange(fullText, note) {
    const q = note.quote;
    if (!q) return null;

    // 1. Fast path: exact substring match
    const exactStart = findQuoteOffset(fullText, note);
    if (exactStart !== -1) {
      return { start: exactStart, end: exactStart + q.length };
    }

    // 2. Fallback: whitespace-insensitive match (handles cross-paragraph / nested-list selections)
    const cq = q.replace(/\s+/g, '');
    if (!cq) return null;
    const { compact, map } = stripWsWithMap(fullText);
    const cp = (note.prefix || '').replace(/\s+/g, '');
    const cs = (note.suffix || '').replace(/\s+/g, '');

    let cStart = -1;
    if (cp || cs) {
      const idx = compact.indexOf(cp + cq + cs);
      if (idx !== -1) cStart = idx + cp.length;
    }
    if (cStart === -1 && cp) {
      const idx = compact.indexOf(cp + cq);
      if (idx !== -1) cStart = idx + cp.length;
    }
    if (cStart === -1 && cs) {
      const idx = compact.indexOf(cq + cs);
      if (idx !== -1) cStart = idx;
    }
    if (cStart === -1) {
      cStart = compact.indexOf(cq);
    }
    if (cStart === -1) return null;

    return {
      start: map[cStart],
      end: map[cStart + cq.length - 1] + 1
    };
  }

  function applyHighlightInContainer(container, note) {
    if (!container) return false;
    const walker = document.createTreeWalker(container, NodeFilter.SHOW_TEXT, {
      acceptNode(node) {
        if (!node.parentElement) return NodeFilter.FILTER_REJECT;
        if (node.parentElement.closest('script, style, mark.rt-hl')) return NodeFilter.FILTER_REJECT;
        return NodeFilter.FILTER_ACCEPT;
      }
    });

    const nodes = [];
    let fullText = '';
    let n;
    while ((n = walker.nextNode())) {
      nodes.push({ node: n, start: fullText.length, end: fullText.length + n.nodeValue.length });
      fullText += n.nodeValue;
    }

    const matchRange = findQuoteRange(fullText, note);
    if (!matchRange) return false;
    const startOffset = matchRange.start;
    const endOffset = matchRange.end;

    // Collect intersecting slices and wrap from end to start so offsets remain valid
    const targets = [];
    for (let i = 0; i < nodes.length; i++) {
      const item = nodes[i];
      if (item.end <= startOffset) continue;
      if (item.start >= endOffset) break;
      const localStart = Math.max(0, startOffset - item.start);
      const localEnd = Math.min(item.node.nodeValue.length, endOffset - item.start);
      if (localEnd > localStart) {
        const sliceText = item.node.nodeValue.slice(localStart, localEnd);
        if (sliceText.trim()) {
          targets.push({ node: item.node, localStart, localEnd });
        }
      }
    }

    const hasNote = !!(note.note && note.note.trim());
    for (let i = targets.length - 1; i >= 0; i--) {
      const t = targets[i];
      let textNode = t.node;
      if (t.localEnd < textNode.nodeValue.length) {
        textNode.splitText(t.localEnd);
      }
      if (t.localStart > 0) {
        textNode = textNode.splitText(t.localStart);
      }
      const mark = document.createElement('mark');
      mark.className = `rt-hl rt-hl-${note.color || 'yellow'}` + (hasNote && i === targets.length - 1 ? ' rt-has-note' : '');
      mark.dataset.hlId = note.id;
      mark.title = hasNote ? `筆記：${note.note}\n（點擊編輯或查看）` : '點擊編輯標記或新增筆記';
      textNode.parentNode.insertBefore(mark, textNode);
      mark.appendChild(textNode);
    }
    return targets.length > 0;
  }

  function applyHighlightToDom(note) {
    const candidates = [];
    const addCandidate = el => {
      if (el && !candidates.includes(el)) candidates.push(el);
    };
    if (note.sectionId) addCandidate(document.getElementById(note.sectionId));
    if (note.tabId) addCandidate(document.getElementById(note.tabId));
    addCandidate(document.querySelector('.main-wrap'));

    for (let i = 0; i < candidates.length; i++) {
      if (applyHighlightInContainer(candidates[i], note)) return true;
    }
    return false;
  }

  function renderAllHighlights() {
    unwrapAllHighlights();
    const list = activeNotes();
    list.forEach(n => applyHighlightToDom(n));
  }

  /* ---------- Notes CRUD & Drawer Rendering ---------- */
  function createHighlight(color, openEditor = false) {
    if (!pendingSel || !pendingSel.quote) return null;
    const now = new Date().toISOString();
    const item = {
      id: uid(),
      tabId: pendingSel.tabId,
      sectionId: pendingSel.sectionId,
      quote: pendingSel.quote,
      prefix: pendingSel.prefix,
      suffix: pendingSel.suffix,
      color: color || 'yellow',
      note: '',
      createdAt: now,
      updatedAt: now
    };
    notes.unshift(item);
    saveNotesLocal(true);
    renderAllHighlights();
    renderNotesList();
    clearBrowserSelection();
    if (openEditor) {
      openDrawer('notes');
      setTimeout(() => {
        const ta = document.querySelector(`textarea[data-note-id="${item.id}"]`);
        if (ta) { ta.focus(); ta.scrollIntoView({ behavior: 'smooth', block: 'center' }); }
      }, 240);
    } else {
      showToast(`已加上${COLOR_LABELS[item.color] || ''}螢光筆`, {
        label: '復原',
        onClick: () => deleteNote(item.id, true)
      });
    }
    return item;
  }

  function updateNote(id, patch) {
    const item = notes.find(n => n.id === id);
    if (!item) return;
    Object.assign(item, patch, { updatedAt: new Date().toISOString() });
    saveNotesLocal(true);
    renderAllHighlights();
  }

  function restoreNote(id) {
    const item = notes.find(n => n.id === id);
    if (!item) return;
    delete item.deletedAt;
    item.updatedAt = new Date().toISOString();
    saveNotesLocal(true);
    renderAllHighlights();
    renderNotesList();
    showToast('已復原劃記');
  }

  function deleteNote(id, isUndoCreate = false) {
    const item = notes.find(n => n.id === id);
    if (!item) return;
    item.deletedAt = new Date().toISOString();
    item.updatedAt = item.deletedAt;
    if (activeHlId === id) hideHlBar();
    if (activeModalNoteId === id) closeNoteModal();
    saveNotesLocal(true);
    renderAllHighlights();
    renderNotesList();
    if (isUndoCreate) {
      showToast('已取消剛才的劃記');
    } else {
      showToast('已取消劃記', {
        label: '復原',
        onClick: () => restoreNote(id)
      });
    }
  }

  function jumpToHighlight(note) {
    if (note.tabId && typeof window.switchTab === 'function') {
      const tabKey = note.tabId.replace(/^panel-/, '');
      window.switchTab(tabKey);
    }
    setTimeout(() => {
      const el = document.querySelector(`mark.rt-hl[data-hl-id="${note.id}"]`)
        || (note.sectionId ? document.getElementById(note.sectionId) : null);
      if (el) {
        el.scrollIntoView({ behavior: 'smooth', block: 'center' });
        el.classList.remove('rt-flash');
        void el.offsetWidth;
        el.classList.add('rt-flash');
      }
      if (window.innerWidth < 900) closeDrawer();
    }, 80);
  }

  function updateNotesBadge() {
    const count = activeNotes().length;
    const topBtn = document.getElementById('notesTopCount');
    if (topBtn) topBtn.textContent = String(count);
    const drawerCnt = document.getElementById('rtDrawerCount');
    if (drawerCnt) drawerCnt.textContent = String(count);
  }

  function renderNotesList() {
    const listEl = document.getElementById('rtNoteList');
    if (!listEl) return;
    const items = activeNotes().filter(n => activeColorFilter === 'ALL' || n.color === activeColorFilter);
    if (!items.length) {
      listEl.innerHTML = `<div class="rt-empty">目前還沒有標記或筆記。<br>在文章中反白任何段落，畫面最下方就會跳出螢光筆、寫筆記與問 Claude 工具列。</div>`;
      return;
    }
    listEl.innerHTML = items.map(n => `
      <div class="rt-note-card" data-color="${escapeHtml(n.color)}" data-card-id="${escapeHtml(n.id)}">
        <div class="rt-note-meta">
          <span>${COLOR_LABELS[n.color] || '重點'}</span>
          <span>${fmtTime(n.updatedAt || n.createdAt)}</span>
        </div>
        <div class="rt-note-quote" data-jump-id="${escapeHtml(n.id)}" title="點擊跳回原文位置">「${escapeHtml(n.quote)}」</div>
        <textarea class="rt-note-textarea" data-note-id="${escapeHtml(n.id)}" placeholder="寫下你的想法、疑問或重點備註…">${escapeHtml(n.note || '')}</textarea>
        <div class="rt-note-footer">
          <div class="rt-color-group">
            ${['yellow', 'green', 'red', 'blue'].map(c => `<button class="rt-color-btn" data-recolor-id="${escapeHtml(n.id)}" data-color="${c}" style="width:18px;height:18px;${n.color === c ? 'border-color:var(--text-bright)' : ''}" type="button" title="改為${COLOR_LABELS[c]}"></button>`).join('')}
          </div>
          <div style="display:flex;gap:5px;">
            <button class="rt-mini-btn" data-ask-id="${escapeHtml(n.id)}" type="button">🤖 問 Claude</button>
            <button class="rt-mini-btn danger" data-del-id="${escapeHtml(n.id)}" type="button">刪除</button>
          </div>
        </div>
      </div>
    `).join('');
  }

  /* ---------- GitHub Private Gist Sync ---------- */
  function updateSyncStatusUI() {
    const el = document.getElementById('rtSyncStatus');
    if (!el) return;
    if (syncStateText) {
      el.textContent = syncStateText;
      return;
    }
    if (!settings.gistToken) {
      el.textContent = '僅存於本裝置（設定 Token 可跨平板同步）';
    } else if (settings.lastSyncAt) {
      el.textContent = `☁️ 已同步（${fmtTime(settings.lastSyncAt)}）`;
    } else {
      el.textContent = '☁️ 已連結 GitHub，點擊同步';
    }
  }

  function mergeNotesList(localList, remoteList) {
    const map = new Map();
    const put = item => {
      if (!item || !item.id) return;
      const cur = map.get(item.id);
      if (!cur || (item.updatedAt || '') > (cur.updatedAt || '')) {
        map.set(item.id, item);
      }
    };
    (localList || []).forEach(put);
    (remoteList || []).forEach(put);
    return Array.from(map.values()).sort((a, b) => (b.createdAt || '').localeCompare(a.createdAt || ''));
  }

  function scheduleGistSync() {
    clearTimeout(syncTimer);
    syncTimer = setTimeout(() => { syncWithGist(true); }, 1500);
  }

  async function findExistingGist(token) {
    const res = await fetch('https://api.github.com/gists?per_page=100', {
      cache: 'no-store',
      headers: {
        'Authorization': 'Bearer ' + token,
        'Accept': 'application/vnd.github+json'
      }
    });
    if (!res.ok) throw new Error('GitHub 驗證失敗（HTTP ' + res.status + '），請檢查 Token 是否勾選 gist 權限');
    const gists = await res.json();
    const found = gists.find(g => g.files && g.files[GIST_FILENAME]);
    return found ? found.id : null;
  }

  async function syncWithGist(silent = false) {
    const token = (settings.gistToken || '').trim();
    if (!token) {
      if (!silent) {
        openSettingsModal();
        showToast('請先填入 GitHub Gist Token 以開啟跨裝置同步');
      }
      return false;
    }
    syncStateText = '☁️ 同步中…';
    updateSyncStatusUI();

    try {
      let gistId = (settings.gistId || '').trim();
      if (!gistId) {
        gistId = await findExistingGist(token);
      }

      let remoteData = { version: 1, stocks: {} };
      if (gistId) {
        const res = await fetch('https://api.github.com/gists/' + encodeURIComponent(gistId), {
          cache: 'no-store',
          headers: {
            'Authorization': 'Bearer ' + token,
            'Accept': 'application/vnd.github+json'
          }
        });
        if (!res.ok) throw new Error('讀取 Gist 失敗（HTTP ' + res.status + '）');
        const gist = await res.json();
        const fileObj = gist.files && gist.files[GIST_FILENAME];
        if (fileObj && fileObj.content) {
          try { remoteData = JSON.parse(fileObj.content); } catch {}
        }
        if (!remoteData.stocks) remoteData.stocks = {};
      }

      const merged = mergeNotesList(notes, remoteData.stocks[TICKER] || []);
      notes = merged;
      remoteData.stocks[TICKER] = merged;
      remoteData.updatedAt = new Date().toISOString();

      const body = JSON.stringify({
        description: GIST_DESC,
        public: false,
        files: {
          [GIST_FILENAME]: { content: JSON.stringify(remoteData, null, 2) }
        }
      });

      const writeUrl = gistId
        ? 'https://api.github.com/gists/' + encodeURIComponent(gistId)
        : 'https://api.github.com/gists';
      const writeRes = await fetch(writeUrl, {
        method: gistId ? 'PATCH' : 'POST',
        headers: {
          'Authorization': 'Bearer ' + token,
          'Accept': 'application/vnd.github+json',
          'Content-Type': 'application/json'
        },
        body
      });
      if (!writeRes.ok) throw new Error('寫入 Gist 失敗（HTTP ' + writeRes.status + '）');
      const savedGist = await writeRes.json();

      saveNotesLocal(false);
      saveSettings({ gistId: savedGist.id, lastSyncAt: new Date().toISOString() });
      syncStateText = '';
      updateSyncStatusUI();
      renderAllHighlights();
      renderNotesList();
      if (!silent) showToast('☁️ 筆記已同步至私密 Gist');
      return true;
    } catch (err) {
      syncStateText = '同步失敗：' + err.message;
      updateSyncStatusUI();
      if (!silent) showToast('同步失敗：' + err.message);
      return false;
    }
  }

  /* ---------- Claude AI Drawer ---------- */
  function buildCopyPromptText(quote) {
    const q = quote || aiContextQuote || '';
    return `我正在閱讀 ${CTX.ticker}（${CTX.companyName}${CTX.subtitle ? '，' + CTX.subtitle : ''}）的投資研究報告，對下面這段不太確定怎麼理解：

「${q}」

請用繁體中文（臺灣用語），假設我是金融外行人，幫我白話拆解：
1. 這段在講什麼？裡面提到的專有名詞或數據代表什麼意思？
2. 用一個簡單的生活例子比喻。
3. 這件事對投資這家公司來說，偏向好消息、壞消息，還是需要注意的風險？`;
  }

  function buildSystemPrompt() {
    return `你是一位友善、講話直白的美股與台股研究助教。使用者是台灣人、自認為金融外行人。
目前正在閱讀的個股報告背景：
- 代號：${CTX.ticker}
- 公司：${CTX.companyName}
- 定位：${CTX.subtitle}
- 報告日期：${CTX.reportDate}

回覆規則：
1. 一律使用繁體中文（臺灣用語）。
2. 解釋段落時，把所有金融術語、縮寫或機構名稱翻成白話，必要時用生活比喻說明。
3. 回答精簡有結構（建議分點），先講結論與白話意思，再講這件事對投資人是好消息、壞消息還是該留意的風險。
4. 誠實客觀，不盲目看多也不刻意恐嚇。`;
  }

  function renderAiMessages() {
    const box = document.getElementById('rtAiMessages');
    if (!box) return;
    if (!aiMessages.length) {
      if (!settings.claudeApiKey) {
        box.innerHTML = `<div class="rt-empty">
          尚未填入 Claude API Key。<br><br>
          <button class="rt-bar-btn primary" type="button" onclick="window.__RT__.openSettings()">⚙️ 填入 Claude API Key</button>
          <div style="margin-top:10px;font-size:12px;">或直接點右上角「📋 複製提問」，貼到你慣用的 AI 視窗也能用。</div>
        </div>`;
      } else if (aiContextQuote) {
        box.innerHTML = `<div class="rt-empty">已帶入上方選取的段落！<br>請在下方輸入你想問這段的特定問題後送出，或直接點「✨ 一鍵白話解釋」。</div>`;
      } else {
        box.innerHTML = `<div class="rt-empty">反白文章中看不懂的段落，點下方「🤖 問 Claude」，就會帶入該段讓你直接針對它發問；也可以直接在下方輸入框提問。</div>`;
      }
      return;
    }
    box.innerHTML = aiMessages.map(m => {
      if (m.role === 'error') {
        return `<div class="rt-msg error">${escapeHtml(m.content)}</div>`;
      }
      if (m.role === 'user') {
        return `<div class="rt-msg user">${escapeHtml(m.display || m.content)}</div>`;
      }
      return `<div class="rt-msg assistant">${renderSimpleMarkdown(m.content)}</div>`;
    }).join('');
    box.scrollTop = box.scrollHeight;
  }

  function startAiForQuote(quote, noteId = null, prefillSelected = '') {
    aiContextQuote = quote;
    aiContextNoteId = noteId;
    const existingItem = noteId ? notes.find(n => n.id === noteId && !n.deletedAt) : null;
    aiContextExistingNote = existingItem && existingItem.note ? existingItem.note.trim().slice(0, 3200) : '';
    aiMessages = [];
    const qBox = document.getElementById('rtAiQuoteBox');
    const qText = document.getElementById('rtAiQuoteText');
    const quick = document.getElementById('rtAiQuick');
    if (qBox && qText) {
      qBox.style.display = quote ? 'block' : 'none';
      qText.textContent = quote;
    }
    if (quick) quick.style.display = 'flex';
    openDrawer('ai');
    renderAiMessages();

    const inp = document.getElementById('rtAiInput');
    if (inp) {
      const cleanPrefill = (prefillSelected || '').replace(/\s+/g, ' ').trim();
      inp.value = cleanPrefill ? `針對「${cleanPrefill}」，請進一步用白話說明` : '';
    }

    if (!settings.claudeApiKey) {
      showToast('請先在設定填入 Claude API Key，或點「複製提問」');
      return;
    }
    setTimeout(() => {
      if (inp) {
        inp.focus();
        if (inp.value) inp.setSelectionRange(inp.value.length, inp.value.length);
      }
    }, 240);
  }

  async function sendToClaude(userText, displayText = null) {
    if (aiStreaming) return;
    const apiKey = (settings.claudeApiKey || '').trim();
    if (!apiKey) {
      openSettingsModal();
      showToast('請先填入 Claude API Key');
      return;
    }

    let fullUserMsg = userText;
    if (!aiMessages.length && aiContextQuote && !userText.includes(aiContextQuote)) {
      if (aiContextExistingNote) {
        fullUserMsg = `針對這段報告原文：「${aiContextQuote}」\n\n（以下是先前已整理在這段下的筆記內容，請接續這個脈絡回答，不必重複已講過的基本介紹）：\n${aiContextExistingNote}\n\n使用者追問：${userText}`;
      } else {
        fullUserMsg = `針對這段報告原文：「${aiContextQuote}」\n\n問題：${userText}`;
      }
    }

    aiMessages.push({ role: 'user', content: fullUserMsg, display: displayText || userText });
    const assistantMsg = { role: 'assistant', content: '思考中…' };
    aiMessages.push(assistantMsg);
    renderAiMessages();

    const apiPayloadMessages = aiMessages
      .filter(m => m.role === 'user' || m.role === 'assistant')
      .slice(0, -1) // exclude placeholder
      .map(m => ({ role: m.role, content: m.content }));

    aiStreaming = true;
    const sendBtn = document.getElementById('rtAiSendBtn');
    if (sendBtn) { sendBtn.disabled = true; sendBtn.textContent = '回答中…'; }

    aiAbortCtrl = new AbortController();
    try {
      const reqBody = {
        model: getActiveModel(),
        max_tokens: 4096,
        stream: true,
        system: buildSystemPrompt(),
        messages: apiPayloadMessages
      };
      if (settings.claudeWebSearch !== false) {
        reqBody.tools = [
          {
            type: 'web_search_20250305',
            name: 'web_search',
            max_uses: 5
          }
        ];
      }

      const res = await fetch('https://api.anthropic.com/v1/messages', {
        method: 'POST',
        signal: aiAbortCtrl.signal,
        headers: {
          'content-type': 'application/json',
          'x-api-key': apiKey,
          'anthropic-version': '2023-06-01',
          'anthropic-dangerous-direct-browser-access': 'true'
        },
        body: JSON.stringify(reqBody)
      });

      if (!res.ok) {
        let errDetail = `HTTP ${res.status}`;
        try {
          const j = await res.json();
          if (j.error && j.error.message) errDetail = j.error.message;
        } catch {}
        throw new Error(errDetail);
      }

      assistantMsg.content = '';
      let showingSearchStatus = false;
      const webSources = [];
      const seenUrls = new Set();
      const reader = res.body.getReader();
      const decoder = new TextDecoder('utf-8');
      let buffer = '';

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split('\n');
        buffer = lines.pop() || '';
        for (const rawLine of lines) {
          const line = rawLine.trim();
          if (!line.startsWith('data:')) continue;
          const payload = line.slice(5).trim();
          if (!payload || payload === '[DONE]') continue;
          try {
            const evt = JSON.parse(payload);
            if (evt.type === 'content_block_start' && evt.content_block) {
              if (evt.content_block.type === 'server_tool_use' && evt.content_block.name === 'web_search') {
                if (!assistantMsg.content) {
                  showingSearchStatus = true;
                  assistantMsg.content = '🌐 正在聯網搜尋最新資料…';
                  renderAiMessages();
                }
              } else if (evt.content_block.type === 'web_search_tool_result' && Array.isArray(evt.content_block.content)) {
                for (const item of evt.content_block.content) {
                  if (item && item.type === 'web_search_result' && item.url && !seenUrls.has(item.url)) {
                    seenUrls.add(item.url);
                    webSources.push({ title: item.title || item.url, url: item.url });
                  }
                }
              }
            } else if (evt.type === 'content_block_delta' && evt.delta && evt.delta.type === 'text_delta') {
              if (showingSearchStatus) {
                assistantMsg.content = '';
                showingSearchStatus = false;
              }
              assistantMsg.content += evt.delta.text;
              renderAiMessages();
            }
          } catch {}
        }
      }
      if (showingSearchStatus) assistantMsg.content = '';
      if (webSources.length) {
        const srcLines = webSources.slice(0, 6).map(s => `- [${s.title.replace(/[\[\]]/g, '')}](${s.url})`).join('\n');
        assistantMsg.content = (assistantMsg.content ? assistantMsg.content + '\n\n' : '') + '**🔎 聯網參考來源**\n' + srcLines;
      }
      if (!assistantMsg.content) assistantMsg.content = '（未收到回覆內容）';
      renderAiMessages();
    } catch (err) {
      aiMessages.pop(); // remove placeholder
      if (err.name !== 'AbortError') {
        aiMessages.push({ role: 'error', content: 'Claude 呼叫失敗：' + err.message });
      }
      renderAiMessages();
    } finally {
      aiStreaming = false;
      aiAbortCtrl = null;
      if (sendBtn) { sendBtn.disabled = false; sendBtn.textContent = '送出'; }
    }
  }

  function saveLastAiReplyToNote() {
    let lastAiIdx = -1;
    for (let i = aiMessages.length - 1; i >= 0; i--) {
      if (aiMessages[i].role === 'assistant' && aiMessages[i].content) {
        lastAiIdx = i;
        break;
      }
    }
    if (lastAiIdx === -1) {
      showToast('目前還沒有 Claude 的回覆可存');
      return;
    }
    const lastAi = aiMessages[lastAiIdx];
    let lastUserQ = '';
    for (let i = lastAiIdx - 1; i >= 0; i--) {
      if (aiMessages[i].role === 'user') {
        lastUserQ = (aiMessages[i].display || aiMessages[i].content || '').replace(/\s+/g, ' ').trim();
        break;
      }
    }
    if (lastUserQ.length > 60) lastUserQ = lastUserQ.slice(0, 60) + '…';

    if (aiContextNoteId) {
      const existing = notes.find(n => n.id === aiContextNoteId && !n.deletedAt);
      if (existing) {
        const hasPrev = !!(existing.note && existing.note.trim());
        const heading = hasPrev
          ? (lastUserQ ? `### 追問：${lastUserQ}` : '### Claude 補充解釋')
          : '### Claude 白話解釋';
        const aiText = `${heading}\n${lastAi.content.trim()}`;
        const mergedNote = hasPrev ? (existing.note.trimEnd() + '\n\n' + aiText) : aiText;
        updateNote(existing.id, { note: mergedNote });
        aiContextExistingNote = mergedNote.slice(0, 3200);
        renderNotesList();
        showToast('已附加到這段筆記最下方');
        return;
      }
    }
    const aiText = (lastUserQ ? `### 提問：${lastUserQ}\n` : '### Claude 白話解釋\n') + lastAi.content.trim();
    if (aiContextQuote) {
      const now = new Date().toISOString();
      const item = {
        id: uid(),
        tabId: pendingSel ? pendingSel.tabId : '',
        sectionId: pendingSel ? pendingSel.sectionId : '',
        quote: aiContextQuote,
        prefix: pendingSel ? pendingSel.prefix : '',
        suffix: pendingSel ? pendingSel.suffix : '',
        color: 'blue',
        note: aiText,
        createdAt: now,
        updatedAt: now
      };
      notes.unshift(item);
      aiContextNoteId = item.id;
      saveNotesLocal(true);
      renderAllHighlights();
      renderNotesList();
      showToast('已標記為藍色疑問並存入筆記');
    } else {
      showToast('請先反白一段文章再存成筆記');
    }
  }

  /* ---------- Drawer & Modal Controls ---------- */
  function openDrawer(tab = 'notes') {
    document.getElementById('rtDrawer').classList.add('open');
    syncBackdrop();
    switchDrawerTab(tab);
  }

  function closeDrawer() {
    document.getElementById('rtDrawer').classList.remove('open');
    syncBackdrop();
  }

  function switchDrawerTab(tab) {
    const isNotes = tab === 'notes';
    document.getElementById('rtTabNotes').classList.toggle('active', isNotes);
    document.getElementById('rtTabAi').classList.toggle('active', !isNotes);
    document.getElementById('rtPaneNotes').classList.toggle('active', isNotes);
    document.getElementById('rtPaneAi').classList.toggle('active', !isNotes);
    const lbl = document.getElementById('rtAiModelLabel');
    if (lbl) lbl.textContent = getActiveModel();
    if (isNotes) renderNotesList();
    else renderAiMessages();
  }

  function openSettingsModal() {
    document.getElementById('rtSetClaudeKey').value = settings.claudeApiKey || '';
    const modelSel = document.getElementById('rtSetClaudeModel');
    const savedModel = settings.claudeModel || 'claude-sonnet-5-6';
    modelSel.value = Array.from(modelSel.options).some(o => o.value === savedModel) ? savedModel : 'claude-sonnet-5-6';
    document.getElementById('rtSetClaudeCustom').value = settings.claudeCustomModel || '';
    document.getElementById('rtSetGistToken').value = settings.gistToken || '';
    document.getElementById('rtSetGistId').value = settings.gistId || '';
    document.getElementById('rtClaudeTestStatus').textContent = '';
    document.getElementById('rtGistTestStatus').textContent = '';
    document.getElementById('rtModal').classList.add('open');
    syncBackdrop();
  }

  function closeSettingsModal() {
    document.getElementById('rtModal').classList.remove('open');
    ['rtSetClaudeKey', 'rtSetGistToken'].forEach(id => {
      const inp = document.getElementById(id);
      if (inp) inp.type = 'password';
      const btn = document.querySelector(`[data-toggle-vis="${id}"]`);
      if (btn) btn.textContent = '👁️ 顯示';
    });
    syncBackdrop();
  }

  function readModalToSettings() {
    saveSettings({
      claudeApiKey: document.getElementById('rtSetClaudeKey').value.trim(),
      claudeModel: document.getElementById('rtSetClaudeModel').value,
      claudeCustomModel: document.getElementById('rtSetClaudeCustom').value.trim(),
      gistToken: document.getElementById('rtSetGistToken').value.trim(),
      gistId: document.getElementById('rtSetGistId').value.trim()
    });
    const lbl = document.getElementById('rtAiModelLabel');
    if (lbl) lbl.textContent = getActiveModel();
  }

  /* ---------- Event Binding ---------- */
  function bindEvents() {
    // Selection listener (debounced for desktop + iPad touch selection)
    let selTimer = null;
    document.addEventListener('selectionchange', () => {
      if (activeModalNoteId) {
        try {
          const sel = window.getSelection();
          if (sel && !sel.isCollapsed && sel.rangeCount > 0) {
            const node = sel.getRangeAt(0).commonAncestorContainer;
            const el = node.nodeType === 3 ? node.parentElement : node;
            if (el && el.closest && el.closest('#rtNoteModal')) {
              const t = sel.toString().replace(/\s+/g, ' ').trim();
              if (t.length >= 2) lastModalSelection = t;
            }
          }
        } catch {}
      }
      clearTimeout(selTimer);
      selTimer = setTimeout(captureSelection, 140);
    });

    // Prevent losing selection when clicking bottom action bar on desktop
    const selBar = document.getElementById('rtSelBar');
    selBar.addEventListener('mousedown', e => { e.preventDefault(); });

    selBar.querySelectorAll('.rt-color-btn').forEach(btn => {
      btn.addEventListener('click', () => createHighlight(btn.dataset.color, false));
    });
    document.getElementById('rtBtnAddNote').addEventListener('click', () => createHighlight('yellow', true));
    document.getElementById('rtBtnAskAi').addEventListener('click', () => {
      if (!pendingSel || !pendingSel.quote) return;
      const q = pendingSel.quote;
      clearBrowserSelection();
      startAiForQuote(q, null);
    });
    document.getElementById('rtBtnCopyPrompt').addEventListener('click', async () => {
      if (!pendingSel || !pendingSel.quote) return;
      const text = buildCopyPromptText(pendingSel.quote);
      try {
        await navigator.clipboard.writeText(text);
        showToast('已複製白話提問詞，直接貼到 AI 視窗即可');
      } catch {
        showToast('複製失敗，請改用長按選取複製');
      }
      clearBrowserSelection();
    });
    document.getElementById('rtBtnCloseBar').addEventListener('click', clearBrowserSelection);

    // Existing highlight quick action bar (for highlights without notes)
    const hlBar = document.getElementById('rtHlBar');
    hlBar.addEventListener('mousedown', e => { e.preventDefault(); });
    hlBar.querySelectorAll('.rt-color-btn').forEach(btn => {
      btn.addEventListener('click', () => {
        if (!activeHlId) return;
        updateNote(activeHlId, { color: btn.dataset.color });
        renderNotesList();
        hlBar.querySelectorAll('.rt-color-btn').forEach(b => b.classList.toggle('active', b === btn));
        showToast(`已改為${COLOR_LABELS[btn.dataset.color] || ''}螢光筆`);
      });
    });
    document.getElementById('rtBtnHlNote').addEventListener('click', () => {
      const id = activeHlId;
      if (!id) return;
      const item = notes.find(n => n.id === id && !n.deletedAt);
      const hasNote = !!(item && item.note && item.note.trim());
      openNoteModal(id, !hasNote);
    });
    document.getElementById('rtBtnHlAsk').addEventListener('click', () => {
      const id = activeHlId;
      if (!id) return;
      const item = notes.find(n => n.id === id && !n.deletedAt);
      hideHlBar();
      if (item) startAiForQuote(item.quote, item.id);
    });
    document.getElementById('rtBtnHlDelete').addEventListener('click', () => {
      if (!activeHlId) return;
      deleteNote(activeHlId);
    });
    document.getElementById('rtBtnCloseHlBar').addEventListener('click', hideHlBar);

    // Centered Reading Modal events
    const noteModal = document.getElementById('rtNoteModal');
    const nmEdit = document.getElementById('rtNmEdit');
    const nmQuote = document.getElementById('rtNmQuote');
    const nmQuoteWrap = document.getElementById('rtNmQuoteWrap');
    if (nmQuoteWrap && nmQuote) {
      nmQuoteWrap.addEventListener('click', () => nmQuote.classList.toggle('expanded'));
    }
    document.getElementById('rtBtnNmToggleEdit').addEventListener('click', () => {
      if (!noteModal) return;
      setNoteModalEditing(!noteModal.classList.contains('editing'));
    });
    document.getElementById('rtBtnCloseNoteModal').addEventListener('click', closeNoteModal);
    document.getElementById('rtBtnNmDrawer').addEventListener('click', () => {
      const id = activeModalNoteId;
      if (!id) return;
      closeNoteModal();
      openDrawer('notes');
      setTimeout(() => {
        const card = document.querySelector(`.rt-note-card[data-card-id="${id}"]`);
        if (card) {
          card.scrollIntoView({ behavior: 'smooth', block: 'center' });
          const ta = card.querySelector('textarea');
          if (ta) ta.focus();
        }
      }, 220);
    });
    noteModal.querySelectorAll('.rt-color-btn').forEach(btn => {
      btn.addEventListener('click', () => {
        if (!activeModalNoteId) return;
        const c = btn.dataset.color;
        updateNote(activeModalNoteId, { color: c });
        renderNotesList();
        noteModal.dataset.color = c;
        noteModal.querySelectorAll('.rt-color-btn').forEach(b => b.classList.toggle('active', b === btn));
        const dot = document.getElementById('rtNmDot');
        const lbl = document.getElementById('rtNmLabel');
        if (dot) dot.dataset.color = c;
        if (lbl) lbl.textContent = COLOR_LABELS[c] || '重點';
        showToast(`已改為${COLOR_LABELS[c] || ''}螢光筆`);
      });
    });
    const nmAskBtn = document.getElementById('rtBtnNmAsk');
    nmAskBtn.addEventListener('mousedown', e => { e.preventDefault(); });
    nmAskBtn.addEventListener('click', () => {
      const id = activeModalNoteId;
      if (!id) return;
      const item = notes.find(n => n.id === id && !n.deletedAt);
      let picked = lastModalSelection;
      try {
        const sel = window.getSelection();
        if (sel && !sel.isCollapsed) {
          const t = sel.toString().replace(/\s+/g, ' ').trim();
          if (t.length >= 2) picked = t;
        }
      } catch {}
      closeNoteModal();
      if (item) startAiForQuote(item.quote, item.id, picked);
    });
    document.getElementById('rtBtnNmDelete').addEventListener('click', () => {
      if (!activeModalNoteId) return;
      deleteNote(activeModalNoteId);
    });
    let nmEditTimer = null;
    if (nmEdit) {
      nmEdit.addEventListener('input', () => {
        const id = activeModalNoteId;
        if (!id) return;
        clearTimeout(nmEditTimer);
        nmEditTimer = setTimeout(() => {
          updateNote(id, { note: nmEdit.value });
          renderNotesList();
        }, 400);
      });
    }

    // Click existing highlight in page -> open reading modal if it has a note, otherwise quick bar
    document.addEventListener('click', e => {
      if (e.target.closest && e.target.closest('#rtHlBar, #rtNoteModal')) return;
      const mark = e.target.closest && e.target.closest('mark.rt-hl');
      if (!mark) {
        if (activeHlId) hideHlBar();
        return;
      }
      const sel = window.getSelection();
      if (sel && !sel.isCollapsed) return; // user is selecting text
      const id = mark.dataset.hlId;
      if (!id) return;
      const item = notes.find(n => n.id === id && !n.deletedAt);
      if (item && item.note && item.note.trim()) {
        openNoteModal(id, false);
      } else {
        openHlBar(id);
      }
    });

    document.addEventListener('keydown', e => {
      if (e.key === 'Escape') {
        if (activeModalNoteId) closeNoteModal();
        if (activeHlId) hideHlBar();
      }
    });

    // Drawer & Modal backdrop
    document.getElementById('rtBackdrop').addEventListener('click', () => {
      closeNoteModal();
      closeSettingsModal();
      closeDrawer();
    });
    document.getElementById('rtBtnCloseDrawer').addEventListener('click', closeDrawer);
    document.getElementById('rtTabNotes').addEventListener('click', () => switchDrawerTab('notes'));
    document.getElementById('rtTabAi').addEventListener('click', () => switchDrawerTab('ai'));
    document.getElementById('rtBtnOpenSettings').addEventListener('click', openSettingsModal);
    document.getElementById('rtBtnCloseModal').addEventListener('click', closeSettingsModal);

    // Color filter chips
    document.getElementById('rtColorFilters').addEventListener('click', e => {
      const chip = e.target.closest('.rt-chip');
      if (!chip) return;
      activeColorFilter = chip.dataset.filter;
      document.querySelectorAll('#rtColorFilters .rt-chip').forEach(c => c.classList.toggle('active', c === chip));
      renderNotesList();
    });

    // Notes list delegation
    const noteList = document.getElementById('rtNoteList');
    noteList.addEventListener('click', e => {
      const jump = e.target.closest('[data-jump-id]');
      if (jump) {
        const n = notes.find(x => x.id === jump.dataset.jumpId);
        if (n) jumpToHighlight(n);
        return;
      }
      const recolor = e.target.closest('[data-recolor-id]');
      if (recolor) {
        updateNote(recolor.dataset.recolorId, { color: recolor.dataset.color });
        renderNotesList();
        return;
      }
      const ask = e.target.closest('[data-ask-id]');
      if (ask) {
        const n = notes.find(x => x.id === ask.dataset.askId);
        if (n) startAiForQuote(n.quote, n.id);
        return;
      }
      const del = e.target.closest('[data-del-id]');
      if (del) {
        deleteNote(del.dataset.delId);
      }
    });

    let noteEditTimer = null;
    noteList.addEventListener('input', e => {
      const ta = e.target.closest('textarea[data-note-id]');
      if (!ta) return;
      clearTimeout(noteEditTimer);
      noteEditTimer = setTimeout(() => {
        updateNote(ta.dataset.noteId, { note: ta.value });
      }, 400);
    });

    // Export / Import / Sync
    document.getElementById('rtBtnSyncNow').addEventListener('click', () => syncWithGist(false));
    document.getElementById('rtBtnExport').addEventListener('click', () => {
      const blob = new Blob([JSON.stringify({ ticker: TICKER, exportedAt: new Date().toISOString(), notes: activeNotes() }, null, 2)], { type: 'application/json' });
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = `${TICKER}_notes_${new Date().toISOString().slice(0, 10)}.json`;
      a.click();
      URL.revokeObjectURL(a.href);
    });
    const importInput = document.getElementById('rtImportFile');
    document.getElementById('rtBtnImport').addEventListener('click', () => importInput.click());
    importInput.addEventListener('change', async () => {
      const file = importInput.files && importInput.files[0];
      if (!file) return;
      try {
        const data = JSON.parse(await file.text());
        const imported = Array.isArray(data) ? data : (data.notes || []);
        notes = mergeNotesList(notes, imported);
        saveNotesLocal(true);
        renderAllHighlights();
        renderNotesList();
        showToast(`已匯入並合併 ${imported.length} 筆筆記`);
      } catch {
        showToast('匯入失敗：檔案格式不正確');
      }
      importInput.value = '';
    });

    // Claude AI pane events
    document.getElementById('rtAiForm').addEventListener('submit', e => {
      e.preventDefault();
      const inp = document.getElementById('rtAiInput');
      const txt = inp.value.trim();
      if (!txt) return;
      inp.value = '';
      sendToClaude(txt);
    });
    document.getElementById('rtAiQuick').addEventListener('click', e => {
      const btn = e.target.closest('[data-q]');
      if (!btn) return;
      sendToClaude(btn.dataset.q);
    });
    document.getElementById('rtBtnSaveAiToNote').addEventListener('click', saveLastAiReplyToNote);
    const webSearchBtn = document.getElementById('rtBtnAiWebSearch');
    function syncWebSearchBtn() {
      if (!webSearchBtn) return;
      const on = settings.claudeWebSearch !== false;
      webSearchBtn.classList.toggle('active', on);
      webSearchBtn.textContent = on ? '🌐 聯網：開' : '🌐 聯網：關';
    }
    syncWebSearchBtn();
    if (webSearchBtn) {
      webSearchBtn.addEventListener('click', () => {
        const next = settings.claudeWebSearch === false;
        saveSettings({ claudeWebSearch: next });
        syncWebSearchBtn();
        showToast(next ? '已開啟 Claude 聯網搜尋' : '已關閉 Claude 聯網搜尋（僅依原文回答）');
      });
    }
    document.getElementById('rtBtnAiClear').addEventListener('click', () => {
      if (aiAbortCtrl) aiAbortCtrl.abort();
      aiMessages = [];
      renderAiMessages();
    });
    document.getElementById('rtBtnAiCopy').addEventListener('click', async () => {
      try {
        await navigator.clipboard.writeText(buildCopyPromptText(aiContextQuote));
        showToast('已複製白話提問詞');
      } catch {
        showToast('複製失敗');
      }
    });

    // Settings Modal buttons
    document.getElementById('rtModal').addEventListener('click', async e => {
      const toggleBtn = e.target.closest('[data-toggle-vis]');
      if (toggleBtn) {
        const inp = document.getElementById(toggleBtn.dataset.toggleVis);
        if (inp) {
          const show = inp.type === 'password';
          inp.type = show ? 'text' : 'password';
          toggleBtn.textContent = show ? '🙈 隱藏' : '👁️ 顯示';
        }
        return;
      }
      const copyBtn = e.target.closest('[data-copy-input]');
      if (copyBtn) {
        const inp = document.getElementById(copyBtn.dataset.copyInput);
        const val = inp ? inp.value.trim() : '';
        if (!val) {
          showToast('目前這個欄位是空的');
          return;
        }
        try {
          await navigator.clipboard.writeText(val);
          showToast('已複製到剪貼簿');
        } catch {
          if (inp) {
            const origType = inp.type;
            inp.type = 'text';
            inp.select();
            document.execCommand('copy');
            inp.type = origType;
            showToast('已複製到剪貼簿');
          }
        }
      }
    });
    document.getElementById('rtBtnSaveSettings').addEventListener('click', () => {
      readModalToSettings();
      closeSettingsModal();
      showToast('設定已儲存於本裝置');
    });

    document.getElementById('rtBtnTestClaude').addEventListener('click', async () => {
      readModalToSettings();
      const st = document.getElementById('rtClaudeTestStatus');
      const key = settings.claudeApiKey;
      if (!key) { st.className = 'rt-set-status err'; st.textContent = '請先填入 API Key'; return; }
      st.className = 'rt-set-status'; st.textContent = '測試連線中…';
      try {
        const res = await fetch('https://api.anthropic.com/v1/messages', {
          method: 'POST',
          headers: {
            'content-type': 'application/json',
            'x-api-key': key,
            'anthropic-version': '2023-06-01',
            'anthropic-dangerous-direct-browser-access': 'true'
          },
          body: JSON.stringify({
            model: getActiveModel(),
            max_tokens: 16,
            messages: [{ role: 'user', content: '回覆 OK 兩字即可' }]
          })
        });
        if (!res.ok) {
          let msg = `HTTP ${res.status}`;
          try { const j = await res.json(); if (j.error?.message) msg = j.error.message; } catch {}
          throw new Error(msg);
        }
        st.className = 'rt-set-status ok';
        st.textContent = `連線成功（${getActiveModel()}）`;
      } catch (err) {
        st.className = 'rt-set-status err';
        st.textContent = '失敗：' + err.message;
      }
    });

    document.getElementById('rtBtnModalSync').addEventListener('click', async () => {
      readModalToSettings();
      const st = document.getElementById('rtGistTestStatus');
      st.className = 'rt-set-status'; st.textContent = '同步中…';
      const ok = await syncWithGist(true);
      if (ok) {
        document.getElementById('rtSetGistId').value = settings.gistId || '';
        st.className = 'rt-set-status ok';
        st.textContent = `同步成功（Gist: ${(settings.gistId || '').slice(0, 8)}…）`;
      } else {
        st.className = 'rt-set-status err';
        st.textContent = syncStateText || '同步失敗';
      }
    });
  }

  /* ---------- Mobile & Tablet Floating Dot Rail + Quick TOC Sheet ---------- */
  function initMobileTocRail() {
    const rail = document.createElement('button');
    rail.type = 'button';
    rail.className = 'rt-dot-rail hidden';
    rail.setAttribute('aria-label', '開啟章節快速跳轉目錄');
    rail.setAttribute('title', '章節快速跳轉');

    const backdrop = document.createElement('div');
    backdrop.className = 'rt-toc-backdrop';

    const sheet = document.createElement('div');
    sheet.className = 'rt-toc-sheet';
    sheet.setAttribute('role', 'dialog');
    sheet.setAttribute('aria-label', '章節快速跳轉');
    sheet.innerHTML = `
      <div class="rt-toc-head">
        <span class="rt-toc-title" id="rtTocTitle">本章目錄</span>
        <div class="rt-toc-actions">
          <button type="button" class="rt-toc-top-btn" id="rtTocTopBtn">↑ 頂部</button>
          <button type="button" class="rt-toc-close-btn" id="rtTocCloseBtn" aria-label="關閉">✕</button>
        </div>
      </div>
      <div class="rt-toc-list" id="rtTocList"></div>
    `;

    document.body.appendChild(rail);
    document.body.appendChild(backdrop);
    document.body.appendChild(sheet);

    const tocTitleEl = sheet.querySelector('#rtTocTitle');
    const tocListEl = sheet.querySelector('#rtTocList');
    const tocTopBtn = sheet.querySelector('#rtTocTopBtn');
    const tocCloseBtn = sheet.querySelector('#rtTocCloseBtn');

    let currentItems = []; // [{ id, label }]
    let activeTargetId = null;
    let scrollTicking = false;

    function getActivePanel() {
      return document.querySelector('.tab-panel.active');
    }

    function openSheet() {
      if (!currentItems.length) return;
      backdrop.classList.add('open');
      sheet.classList.add('open');
      const activeBtn = tocListEl.querySelector('.rt-toc-item.active');
      if (activeBtn) {
        activeBtn.scrollIntoView({ block: 'nearest' });
      }
    }

    function closeSheet() {
      backdrop.classList.remove('open');
      sheet.classList.remove('open');
    }

    function scrollToSection(id) {
      const target = document.getElementById(id);
      if (!target) return;
      const topbar = document.querySelector('.topbar');
      const offset = (topbar ? topbar.getBoundingClientRect().height : 96) + 14;
      const y = target.getBoundingClientRect().top + window.scrollY - offset;
      window.scrollTo({ top: Math.max(0, y), behavior: 'smooth' });
      setActiveId(id);
    }

    function setActiveId(id) {
      if (!id || id === activeTargetId) return;
      activeTargetId = id;
      rail.querySelectorAll('.rt-dot-item').forEach(dot => {
        dot.classList.toggle('active', dot.dataset.target === id);
      });
      tocListEl.querySelectorAll('.rt-toc-item').forEach(btn => {
        btn.classList.toggle('active', btn.dataset.target === id);
      });
    }

    function computeActiveFromScroll() {
      if (!currentItems.length) return;
      const panel = getActivePanel();
      if (!panel) return;
      const topbar = document.querySelector('.topbar');
      const threshold = (topbar ? topbar.getBoundingClientRect().height : 96) + 40;
      let chosen = currentItems[0].id;
      for (const item of currentItems) {
        const el = document.getElementById(item.id);
        if (!el) continue;
        const rect = el.getBoundingClientRect();
        if (rect.top <= threshold) {
          chosen = item.id;
        } else {
          break;
        }
      }
      // If scrolled near the very bottom, highlight the last section
      if (window.innerHeight + window.scrollY >= document.documentElement.scrollHeight - 24) {
        chosen = currentItems[currentItems.length - 1].id;
      }
      setActiveId(chosen);
    }

    function rebuildRail() {
      closeSheet();
      const panel = getActivePanel();
      const links = panel ? Array.from(panel.querySelectorAll('.toc-nav .toc-link')) : [];
      if (!links.length) {
        currentItems = [];
        activeTargetId = null;
        rail.classList.add('hidden');
        rail.innerHTML = '';
        tocListEl.innerHTML = '';
        return;
      }

      const titleEl = panel.querySelector('.toc-title');
      tocTitleEl.textContent = (titleEl && titleEl.textContent.trim()) || '本章目錄';

      currentItems = links.map(a => ({
        id: a.dataset.target || (a.getAttribute('href') || '').replace(/^#/, ''),
        label: (a.textContent || '').trim()
      })).filter(x => x.id);

      const activeLink = links.find(a => a.classList.contains('active'));
      const initialId = (activeLink && activeLink.dataset.target) || (currentItems[0] && currentItems[0].id);

      rail.innerHTML =
        '<span class="rt-dot-menu-ico" aria-hidden="true"><span></span><span></span><span></span></span>' +
        currentItems.map(item =>
          `<span class="rt-dot-item${item.id === initialId ? ' active' : ''}" data-target="${escapeHtml(item.id)}"></span>`
        ).join('');

      tocListEl.innerHTML = currentItems.map(item =>
        `<button type="button" class="rt-toc-item${item.id === initialId ? ' active' : ''}" data-target="${escapeHtml(item.id)}">
          <span class="rt-toc-item-dot" aria-hidden="true"></span>
          <span class="rt-toc-item-label">${escapeHtml(item.label)}</span>
        </button>`
      ).join('');

      activeTargetId = initialId;
      rail.classList.remove('hidden');
      computeActiveFromScroll();
    }

    rail.addEventListener('click', () => {
      if (sheet.classList.contains('open')) closeSheet();
      else openSheet();
    });
    backdrop.addEventListener('click', closeSheet);
    tocCloseBtn.addEventListener('click', closeSheet);
    tocTopBtn.addEventListener('click', () => {
      closeSheet();
      window.scrollTo({ top: 0, behavior: 'smooth' });
      if (currentItems.length) setActiveId(currentItems[0].id);
    });
    tocListEl.addEventListener('click', e => {
      const btn = e.target.closest('.rt-toc-item');
      if (!btn) return;
      const targetId = btn.dataset.target;
      closeSheet();
      scrollToSection(targetId);
    });
    document.addEventListener('keydown', e => {
      if (e.key === 'Escape' && sheet.classList.contains('open')) closeSheet();
    });

    // Keep dots synced on scroll
    window.addEventListener('scroll', () => {
      if (!currentItems.length || scrollTicking) return;
      scrollTicking = true;
      requestAnimationFrame(() => {
        scrollTicking = false;
        computeActiveFromScroll();
      });
    }, { passive: true });

    // Observe tab switches (.tab-panel class changes)
    const panelObserver = new MutationObserver(() => rebuildRail());
    document.querySelectorAll('.tab-panel').forEach(p => {
      panelObserver.observe(p, { attributes: true, attributeFilter: ['class'] });
    });

    // Also sync if desktop TOC active class updates
    const linkObserver = new MutationObserver(mutations => {
      for (const m of mutations) {
        const el = m.target;
        if (el.classList && el.classList.contains('active') && el.dataset.target) {
          const panel = getActivePanel();
          if (panel && panel.contains(el)) {
            setActiveId(el.dataset.target);
          }
        }
      }
    });
    document.querySelectorAll('.toc-nav .toc-link').forEach(l => {
      linkObserver.observe(l, { attributes: true, attributeFilter: ['class'] });
    });

    rebuildRail();
  }

  /* ---------- Init ---------- */
  window.__RT__ = {
    openNotes: () => openDrawer('notes'),
    openAi: () => openDrawer('ai'),
    openSettings: () => openSettingsModal(),
    syncNow: () => syncWithGist(false)
  };

  function init() {
    injectUI();
    loadNotesLocal();
    bindEvents();
    initMobileTocRail();
    updateNotesBadge();
    updateSyncStatusUI();
    renderAllHighlights();
    // Auto-pull latest notes from Gist in background if token is configured
    if (settings.gistToken) {
      syncWithGist(true);
    }
    // Also auto-sync when switching back to this tab (e.g., from PC to tablet)
    document.addEventListener('visibilitychange', () => {
      if (document.visibilityState === 'visible' && settings.gistToken) {
        syncWithGist(true);
      }
    });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
