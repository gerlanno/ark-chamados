(function () {
  const THEME_KEY = 'ARK_theme_v1';
  const MAX_NOTE_FILES = 4;

  const MODAL_CONTAINER_IDS = [
    'newTicketModalContainer',
    'detailModalContainer',
    'usersModalContainer',
    'exportModalContainer',
    'bulkCloseModalContainer',
    'ticketOpeningModalContainer',
    'passwordModalContainer',
  ];
  // Selects trocados via OOB a cada atualização: se um deles estiver em foco (lista aberta),
  // a atualização automática espera para não fechar a lista na mão do usuário.
  const OOB_FILTER_IDS = ['assigneeFilter', 'bdeskFilter'];
  const SEARCH_IDLE_MS = 4000;

  let pendingConfirmFn = null;
  let queueRefreshInFlight = false;
  let lastSearchTypingAt = 0;
  let pendingCancelFn = null;
  let notePendingFiles = [];

  function syncThemeUI() {
    const toggleBtn = document.getElementById('themeToggleBtn');
    const sunIcon = document.getElementById('sunIcon');
    const moonIcon = document.getElementById('moonIcon');
    if (!toggleBtn || !sunIcon || !moonIcon) return;

    const isDark = document.documentElement.classList.contains('dark');
    sunIcon.classList.toggle('hidden', !isDark);
    moonIcon.classList.toggle('hidden', isDark);
    toggleBtn.title = isDark ? 'Mudar para modo claro' : 'Mudar para modo escuro';
  }

  function initThemeToggle() {
    const toggleBtn = document.getElementById('themeToggleBtn');
    if (toggleBtn && !toggleBtn.dataset.arkBound) {
      toggleBtn.dataset.arkBound = '1';
      toggleBtn.addEventListener('click', () => {
        const isDark = document.documentElement.classList.toggle('dark');
        try {
          localStorage.setItem(THEME_KEY, isDark ? 'dark' : 'light');
        } catch (e) {}
        syncThemeUI();
      });
    }
    syncThemeUI();
  }

  function openConfirmModal({ title, message, onConfirm, onCancel }) {
    const modal = document.getElementById('confirmModal');
    const titleEl = document.getElementById('confirmModalTitle');
    const msgEl = document.getElementById('confirmModalMessage');
    if (!modal || !titleEl || !msgEl) return;

    titleEl.textContent = title || 'Confirmar ação';
    msgEl.textContent = message || 'Deseja realmente prosseguir com esta alteração?';
    pendingConfirmFn = typeof onConfirm === 'function' ? onConfirm : null;
    pendingCancelFn = typeof onCancel === 'function' ? onCancel : null;

    modal.classList.remove('hidden');
    modal.classList.add('flex');
  }

  function closeConfirmModal(runCancel) {
    const modal = document.getElementById('confirmModal');
    if (!modal) return;
    modal.classList.add('hidden');
    modal.classList.remove('flex');

    const cancelFn = pendingCancelFn;
    pendingConfirmFn = null;
    pendingCancelFn = null;
    if (runCancel && typeof cancelFn === 'function') {
      cancelFn();
    }
  }

  function openImageLightbox(src, name) {
    const modal = document.getElementById('imageLightboxModal');
    const imgEl = document.getElementById('lightboxImageEl');
    const nameEl = document.getElementById('lightboxImageName');
    if (!modal || !imgEl || !nameEl || !src) return;

    imgEl.src = src;
    nameEl.textContent = name || 'Imagem anexada';
    modal.classList.remove('hidden');
    modal.classList.add('flex');
  }

  function closeImageLightbox() {
    const modal = document.getElementById('imageLightboxModal');
    const imgEl = document.getElementById('lightboxImageEl');
    if (!modal || !imgEl) return;
    modal.classList.add('hidden');
    modal.classList.remove('flex');
    imgEl.src = '';
  }

  function closeModalContainer(containerId) {
    const el = document.getElementById(containerId);
    if (el) {
      el.innerHTML = '';
    }
  }

  function isAnyModalOpen() {
    const containerOpen = MODAL_CONTAINER_IDS.some((id) => {
      const el = document.getElementById(id);
      return el && el.children.length > 0;
    });
    if (containerOpen) return true;
    return ['confirmModal', 'imageLightboxModal'].some((id) => {
      const el = document.getElementById(id);
      return el && !el.classList.contains('hidden');
    });
  }

  function isUserBusyWithFilters() {
    if (Date.now() - lastSearchTypingAt < SEARCH_IDLE_MS) return true;
    // Painel de seleção múltipla aberto: o usuário está escolhendo opções.
    if (document.querySelector('.ark-multi-panel:not(.hidden)')) return true;
    const active = document.activeElement;
    if (!active) return false;
    // Foco dentro de um componente de seleção múltipla conta pelo id do componente.
    const multi = active.closest ? active.closest('.ark-multi') : null;
    const focusId = multi ? multi.id : active.id;
    return OOB_FILTER_IDS.includes(focusId);
  }

  /* ---------- Filtro de seleção múltipla (.ark-multi) ---------- */
  // Genérico: funciona na fila e em qualquer modal que inclua multi_select_filter.html.

  // Opções que são atalhos sobrepostos a outras (grupos de status, "Atribuídos a mim").
  // "Todos" não marca essas: senão desmarcar um status não excluiria nada, porque o
  // grupo continuaria trazendo os chamados dele.
  function isOverlapOption(cb) {
    return cb.value.startsWith('__GROUP_') || cb.value === '__ME__';
  }

  function optionLabel(cb) {
    const label = cb.closest('label');
    return label ? label.textContent.trim() : cb.value;
  }

  function updateMultiLabel(root) {
    if (!root) return;
    const labelEl = root.querySelector('.ark-multi-label');
    if (!labelEl) return;
    const checked = root.querySelectorAll('input[type="checkbox"]:checked');
    let text = root.dataset.labelAll || '';
    // Marcou "Todos" e tirou alguns: mostra "Todos exceto ..." (todos = sem filtro).
    const all = Array.from(root.querySelectorAll('input[type="checkbox"]'));
    const concrete = all.filter((cb) => !isOverlapOption(cb));
    const overlapChecked = all.some((cb) => cb.checked && isOverlapOption(cb));
    const missing = concrete.filter((cb) => !cb.checked);
    if (!overlapChecked && concrete.length > 2 && checked.length > 1 && missing.length <= 2) {
      text = missing.length === 0
        ? text
        : `Todos exceto ${missing.map(optionLabel).join(', ')}`;
      labelEl.textContent = text;
      labelEl.title = text;
      return;
    }
    labelEl.title = '';
    if (checked.length === 1) {
      const optLabel = checked[0].closest('label');
      text = optLabel ? optLabel.textContent.trim() : checked[0].value;
    } else if (checked.length > 1) {
      text = `${checked.length} selecionados`;
    }
    labelEl.textContent = text;
  }

  function updateAllMultiLabels(scope) {
    (scope || document).querySelectorAll('.ark-multi').forEach(updateMultiLabel);
  }

  function resetMultiSearch(root) {
    const search = root.querySelector('.ark-multi-search');
    if (search) search.value = '';
    root.querySelectorAll('.ark-multi-option').forEach((opt) => opt.classList.remove('hidden'));
  }

  function openMultiPanel(root) {
    const panel = root.querySelector('.ark-multi-panel');
    if (!panel) return;
    closeAllMultiPanels(root);
    panel.classList.remove('hidden');
    const toggle = root.querySelector('.ark-multi-toggle');
    if (toggle) toggle.setAttribute('aria-expanded', 'true');
    const search = root.querySelector('.ark-multi-search');
    if (search) search.focus();
  }

  function closeMultiPanel(root) {
    const panel = root.querySelector('.ark-multi-panel');
    if (!panel || panel.classList.contains('hidden')) return;
    panel.classList.add('hidden');
    const toggle = root.querySelector('.ark-multi-toggle');
    if (toggle) toggle.setAttribute('aria-expanded', 'false');
    resetMultiSearch(root);
  }

  function closeAllMultiPanels(except) {
    document.querySelectorAll('.ark-multi-panel:not(.hidden)').forEach((panel) => {
      const root = panel.closest('.ark-multi');
      if (root && root !== except) closeMultiPanel(root);
    });
  }

  function setMultiValues(root, values) {
    root.querySelectorAll('input[type="checkbox"]').forEach((cb) => {
      cb.checked = values.includes(cb.value);
    });
    updateMultiLabel(root);
  }

  function initMultiSelect() {
    // Fase de captura: clique fora do componente fecha o painel aberto. (Clicar no fundo
    // do modal não fecha o modal, então aqui não há mais o que barrar.)
    document.addEventListener(
      'click',
      (e) => {
        document.querySelectorAll('.ark-multi-panel:not(.hidden)').forEach((panel) => {
          const root = panel.closest('.ark-multi');
          if (!root || root.contains(e.target)) return;
          closeMultiPanel(root);
        });
      },
      true
    );

    document.addEventListener(
      'keydown',
      (e) => {
        if (e.key === 'Escape') {
          const panel = document.querySelector('.ark-multi-panel:not(.hidden)');
          if (!panel) return;
          const root = panel.closest('.ark-multi');
          closeAllMultiPanels();
          const toggle = root && root.querySelector('.ark-multi-toggle');
          if (toggle) toggle.focus();
          e.preventDefault();
          e.stopPropagation();
          return;
        }
        // Enter na busca do painel não deve enviar o formulário.
        if (e.key === 'Enter' && e.target.closest && e.target.closest('.ark-multi-search')) {
          e.preventDefault();
        }
      },
      true
    );

    // Painel aberto pausa o auto-refresh da fila; por isso ele fecha quando o foco sai do
    // componente pelo teclado (Tab) ou quando a janela perde o foco. Cliques do mouse ficam
    // com o handler de clique acima, então o focusout causado por um clique é ignorado.
    let multiPointerDown = false;
    document.addEventListener('pointerdown', () => { multiPointerDown = true; }, true);
    document.addEventListener('pointerup', () => { multiPointerDown = false; }, true);
    document.addEventListener('pointercancel', () => { multiPointerDown = false; }, true);

    document.addEventListener('focusout', (e) => {
      const root = e.target.closest && e.target.closest('.ark-multi');
      if (!root || multiPointerDown) return;
      const panel = root.querySelector('.ark-multi-panel');
      if (!panel || panel.classList.contains('hidden')) return;
      if (e.relatedTarget && root.contains(e.relatedTarget)) return;
      // Decide depois que o foco assentar: se o componente foi trocado pelo htmx (Visão Geral
      // re-renderiza o form e reabre o painel no componente novo), o antigo já saiu do DOM.
      setTimeout(() => {
        if (!root.isConnected) return;
        const active = document.activeElement;
        if (document.hasFocus() && active && root.contains(active)) return;
        closeMultiPanel(root);
      }, 0);
    });

    // O campo de busca do painel não tem name, mas o "change" dele subiria até o form
    // (hx-trigger="change") e dispararia uma consulta à toa.
    document.addEventListener(
      'change',
      (e) => {
        if (e.target.classList && e.target.classList.contains('ark-multi-search')) {
          e.stopPropagation();
        }
      },
      true
    );

    document.addEventListener('click', (e) => {
      const toggle = e.target.closest('.ark-multi-toggle');
      if (toggle) {
        const root = toggle.closest('.ark-multi');
        const panel = root && root.querySelector('.ark-multi-panel');
        if (!panel) return;
        if (panel.classList.contains('hidden')) openMultiPanel(root);
        else closeMultiPanel(root);
        return;
      }

      const allBtn = e.target.closest('.ark-multi-all');
      if (allBtn) {
        const root = allBtn.closest('.ark-multi');
        if (!root) return;
        const search = root.querySelector('.ark-multi-search');
        const searching = !!(search && search.value.trim());
        let changed = false;
        root.querySelectorAll('.ark-multi-option').forEach((opt) => {
          const cb = opt.querySelector('input[type="checkbox"]');
          if (!cb) return;
          let want;
          if (isOverlapOption(cb)) want = searching ? cb.checked : false; // atalhos saem
          else want = opt.classList.contains('hidden') ? cb.checked : true; // só os da busca
          if (cb.checked !== want) { cb.checked = want; changed = true; }
        });
        updateMultiLabel(root);
        if (changed) root.dispatchEvent(new Event('change', { bubbles: true }));
        return;
      }

      const clearBtn = e.target.closest('.ark-multi-clear');
      if (clearBtn) {
        const root = clearBtn.closest('.ark-multi');
        if (!root) return;
        const hadChecked = !!root.querySelector('input[type="checkbox"]:checked');
        setMultiValues(root, []);
        // Avisa o form (htmx escuta "change"), só se algo mudou.
        if (hadChecked) root.dispatchEvent(new Event('change', { bubbles: true }));
      }
    });

    document.addEventListener('input', (e) => {
      const search = e.target.closest && e.target.closest('.ark-multi-search');
      if (!search) return;
      const root = search.closest('.ark-multi');
      const term = search.value.trim().toLocaleLowerCase('pt-BR');
      root.querySelectorAll('.ark-multi-option').forEach((opt) => {
        const match = !term || opt.textContent.toLocaleLowerCase('pt-BR').includes(term);
        opt.classList.toggle('hidden', !match);
      });
    });

    document.addEventListener('change', (e) => {
      const root = e.target.closest && e.target.closest('.ark-multi');
      if (root) updateMultiLabel(root);
    });

    // Troca OOB com o painel aberto fecharia a lista na mão do usuário: pula essa troca
    // (as marcações atuais já são as que foram enviadas; a próxima atualização traz as opções novas).
    document.body.addEventListener('htmx:oobBeforeSwap', (e) => {
      const target = e.detail && e.detail.target;
      if (!target || !target.classList || !target.classList.contains('ark-multi')) return;
      const panel = target.querySelector('.ark-multi-panel');
      if (panel && !panel.classList.contains('hidden')) e.detail.shouldSwap = false;
    });

    // Quando a troca substitui o próprio componente (ex.: form da Visão Geral, que é
    // re-renderizado a cada marcação), reabre o painel que estava aberto, com a mesma busca
    // e a mesma rolagem, para o usuário continuar marcando opções.
    let reopenMulti = null;
    document.body.addEventListener('htmx:beforeSwap', (e) => {
      reopenMulti = null;
      const target = e.detail && e.detail.target;
      const panel = document.querySelector('.ark-multi-panel:not(.hidden)');
      if (!target || !panel || !target.contains(panel)) return;
      const root = panel.closest('.ark-multi');
      if (!root || !root.id) return;
      const search = root.querySelector('.ark-multi-search');
      const list = root.querySelector('.ark-multi-options');
      reopenMulti = {
        id: root.id,
        term: search ? search.value : '',
        scrollTop: list ? list.scrollTop : 0,
      };
    });

    document.body.addEventListener('htmx:afterSwap', () => {
      updateAllMultiLabels();
      if (!reopenMulti) return;
      const state = reopenMulti;
      reopenMulti = null;
      const root = document.getElementById(state.id);
      if (!root || !root.classList.contains('ark-multi')) return;
      openMultiPanel(root);
      const search = root.querySelector('.ark-multi-search');
      if (search && state.term) {
        search.value = state.term;
        search.dispatchEvent(new Event('input', { bubbles: true }));
      }
      const list = root.querySelector('.ark-multi-options');
      if (list) list.scrollTop = state.scrollTop;
    });
    document.body.addEventListener('htmx:oobAfterSwap', () => updateAllMultiLabels());

    updateAllMultiLabels();
  }

  /**
   * Recarrega fila + KPIs + selects dinâmicos mantendo filtros, busca e página atuais.
   * force=true: ação do próprio usuário (sempre atualiza a fila por trás do modal).
   * force=false: atualização periódica (pausa com modal aberto, digitação ou aba oculta).
   */
  function refreshQueue(force) {
    const form = document.getElementById('filtersForm');
    const container = document.getElementById('ticketsListContainer');
    if (!form || !container || !window.htmx) return;
    if (!force) {
      if (document.hidden || isAnyModalOpen() || isUserBusyWithFilters()) return;
    }
    if (queueRefreshInFlight) return;

    const extraValues = {};
    const section = document.getElementById('ticketsTableSection');
    const page = section ? section.dataset.page : '';
    if (page && page !== '1') extraValues.page = page;

    // source=form: o htmx envia os filtros atuais do formulário e aplica o hx-sync dele,
    // então uma troca de filtro feita no meio cancela esta atualização (sem resposta velha).
    queueRefreshInFlight = true;
    htmx
      .ajax('GET', form.getAttribute('hx-get'), {
        source: form,
        target: '#ticketsListContainer',
        swap: 'innerHTML',
        values: extraValues,
      })
      .finally(() => {
        queueRefreshInFlight = false;
      });
  }

  function initQueueAutoRefresh() {
    const form = document.getElementById('filtersForm');
    if (!form || form.dataset.arkAutoRefresh) return;
    form.dataset.arkAutoRefresh = '1';

    const intervalMs = parseInt(form.dataset.autoRefreshMs || '20000', 10) || 20000;
    window.setInterval(() => refreshQueue(false), intervalMs);

    document.addEventListener('visibilitychange', () => {
      if (!document.hidden) refreshQueue(false);
    });

    const searchInput = document.getElementById('searchInput');
    if (searchInput) {
      searchInput.addEventListener('input', () => {
        lastSearchTypingAt = Date.now();
      });
    }

    // Ação do próprio usuário (criar, atribuir, status, transferir, encerrar...).
    document.body.addEventListener('arkTicketsChanged', () => refreshQueue(true));
  }

  function initStaticModals() {
    const confirmModal = document.getElementById('confirmModal');
    const cancelConfirmBtn = document.getElementById('cancelConfirmBtn');
    const proceedConfirmBtn = document.getElementById('proceedConfirmBtn');
    const lightboxModal = document.getElementById('imageLightboxModal');
    const closeLightboxBtn = document.getElementById('closeLightboxBtn');

    if (cancelConfirmBtn && !cancelConfirmBtn.dataset.arkBound) {
      cancelConfirmBtn.dataset.arkBound = '1';
      cancelConfirmBtn.addEventListener('click', () => closeConfirmModal(true));
    }
    if (confirmModal && !confirmModal.dataset.arkBound) {
      confirmModal.dataset.arkBound = '1';
      confirmModal.addEventListener('click', (e) => {
        if (e.target === confirmModal) closeConfirmModal(true);
      });
    }
    if (proceedConfirmBtn && !proceedConfirmBtn.dataset.arkBound) {
      proceedConfirmBtn.dataset.arkBound = '1';
      proceedConfirmBtn.addEventListener('click', () => {
        const fn = pendingConfirmFn;
        closeConfirmModal(false);
        if (typeof fn === 'function') fn();
      });
    }

    if (closeLightboxBtn && !closeLightboxBtn.dataset.arkBound) {
      closeLightboxBtn.dataset.arkBound = '1';
      closeLightboxBtn.addEventListener('click', closeImageLightbox);
    }
    if (lightboxModal && !lightboxModal.dataset.arkBound) {
      lightboxModal.dataset.arkBound = '1';
      lightboxModal.addEventListener('click', (e) => {
        if (e.target === lightboxModal) closeImageLightbox();
      });
    }
  }

  function setDetailTab(tabName) {
    const tabNotesBtn = document.getElementById('tabNotesBtn');
    const tabLogsBtn = document.getElementById('tabLogsBtn');
    const notesTabPanel = document.getElementById('notesTabPanel');
    const logsTabPanel = document.getElementById('logsTabPanel');
    const notesCountBadge = document.getElementById('notesCountBadge');
    const logsCountBadge = document.getElementById('logsCountBadge');
    if (!tabNotesBtn || !tabLogsBtn || !notesTabPanel || !logsTabPanel) return;

    const isNotes = tabName !== 'logs';
    const activeTabVal = isNotes ? 'notes' : 'logs';

    document.querySelectorAll('.ark-active-tab-input').forEach((input) => {
      input.value = activeTabVal;
    });

    notesTabPanel.classList.toggle('hidden', !isNotes);
    logsTabPanel.classList.toggle('hidden', isNotes);
    tabNotesBtn.setAttribute('aria-selected', String(isNotes));
    tabLogsBtn.setAttribute('aria-selected', String(!isNotes));

    const activeBtnClass =
      'inline-flex items-center gap-2 border-b-2 border-brand-600 px-4 py-2.5 text-xs font-bold uppercase tracking-wider text-brand-700 transition';
    const inactiveBtnClass =
      'inline-flex items-center gap-2 border-b-2 border-transparent px-4 py-2.5 text-xs font-bold uppercase tracking-wider text-slate-500 hover:text-slate-800 transition';
    const activeBadgeClass =
      'rounded-full bg-brand-50 px-2 py-0.5 text-[11px] font-semibold text-brand-700';
    const inactiveBadgeClass =
      'rounded-full bg-slate-100 px-2 py-0.5 text-[11px] font-semibold text-slate-600';

    tabNotesBtn.className = isNotes ? activeBtnClass : inactiveBtnClass;
    if (notesCountBadge) notesCountBadge.className = isNotes ? activeBadgeClass : inactiveBadgeClass;

    tabLogsBtn.className = isNotes ? inactiveBtnClass : activeBtnClass;
    if (logsCountBadge) logsCountBadge.className = isNotes ? inactiveBadgeClass : activeBadgeClass;
  }

  function syncNoteFileInput() {
    const fileInput = document.getElementById('noteImageInput');
    if (!fileInput) return;
    const dt = new DataTransfer();
    notePendingFiles.forEach((f) => dt.items.add(f));
    fileInput.files = dt.files;
  }

  function showNoteError(msg) {
    const errEl = document.getElementById('noteAttachmentError');
    if (!errEl) return;
    if (!msg) {
      errEl.textContent = '';
      errEl.classList.add('hidden');
      return;
    }
    errEl.textContent = msg;
    errEl.classList.remove('hidden');
  }

  function formatBytes(bytes) {
    if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
    if (bytes >= 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
    return `${bytes} B`;
  }

  function renderNotePendingImages() {
    const grid = document.getElementById('notePendingImagesGrid');
    const countLabel = document.getElementById('noteAttachmentsCount');
    if (!grid || !countLabel) return;

    if (notePendingFiles.length === 0) {
      grid.classList.add('hidden');
      grid.classList.remove('grid');
      grid.innerHTML = '';
      countLabel.textContent = `Máx. ${MAX_NOTE_FILES} arquivos (até 10 MB cada)`;
      return;
    }

    countLabel.textContent = `${notePendingFiles.length} de ${MAX_NOTE_FILES} arquivo(s) anexado(s)`;
    grid.classList.remove('hidden');
    grid.classList.add('grid');
    grid.innerHTML = '';

    notePendingFiles.forEach((file, idx) => {
      const card = document.createElement('div');
      card.className = 'group relative overflow-hidden rounded-xl border border-slate-200 bg-slate-50';

      const isImage = file.type && file.type.startsWith('image/');
      if (isImage) {
        const url = URL.createObjectURL(file);
        const img = document.createElement('img');
        img.src = url;
        img.alt = file.name || 'Imagem';
        img.className = 'h-24 w-full object-cover cursor-zoom-in';
        img.addEventListener('click', () => openImageLightbox(url, file.name));
        card.appendChild(img);
      } else {
        const docBox = document.createElement('div');
        docBox.className = 'flex h-24 flex-col items-center justify-center bg-white px-2 text-center';
        const ext = (file.name || '').includes('.')
          ? file.name.split('.').pop().toUpperCase().slice(0, 6)
          : 'ARQ';
        const badge = document.createElement('span');
        badge.className = 'rounded-md bg-brand-50 px-2 py-0.5 font-mono text-[10px] font-bold text-brand-700';
        badge.textContent = ext;
        const sizeEl = document.createElement('span');
        sizeEl.className = 'mt-1 text-[10px] text-slate-400';
        sizeEl.textContent = formatBytes(file.size || 0);
        docBox.appendChild(badge);
        docBox.appendChild(sizeEl);
        card.appendChild(docBox);
      }

      const rmBtn = document.createElement('button');
      rmBtn.type = 'button';
      rmBtn.title = 'Remover arquivo';
      rmBtn.className =
        'absolute right-1.5 top-1.5 flex h-6 w-6 items-center justify-center rounded-full bg-slate-900/75 text-white hover:bg-rose-600 transition';
      rmBtn.innerHTML =
        '<svg class="h-3.5 w-3.5" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="2.2"><path stroke-linecap="round" stroke-linejoin="round" d="M6 18L18 6M6 6l12 12" /></svg>';
      rmBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        notePendingFiles.splice(idx, 1);
        syncNoteFileInput();
        showNoteError('');
        renderNotePendingImages();
      });

      const caption = document.createElement('div');
      caption.className = 'truncate px-2 py-1 text-[10px] font-medium text-slate-500';
      caption.textContent = file.name || 'anexo';

      card.appendChild(rmBtn);
      card.appendChild(caption);
      grid.appendChild(card);
    });
  }

  function addIncomingNoteFiles(fileList) {
    const files = Array.from(fileList || []).filter((f) => f && f.size >= 0);
    if (files.length === 0) {
      showNoteError('Selecione pelo menos um arquivo válido.');
      return;
    }

    const availableSlots = MAX_NOTE_FILES - notePendingFiles.length;
    if (availableSlots <= 0) {
      showNoteError(`Limite de ${MAX_NOTE_FILES} arquivos por anotação atingido.`);
      return;
    }

    showNoteError('');
    const slice = files.slice(0, availableSlots);
    if (files.length > availableSlots) {
      showNoteError(
        `Apenas ${availableSlots} arquivo(s) adicional(is) foram incluídos (limite de ${MAX_NOTE_FILES}).`
      );
    }

    slice.forEach((f) => notePendingFiles.push(f));
    syncNoteFileInput();
    renderNotePendingImages();
  }

  function syncBdeskButtonState() {
    const bdeskInput = document.getElementById('detailBdeskInput');
    const bdeskSaveBtn = document.getElementById('saveBdeskBtn');
    const bdeskFeedback = document.getElementById('detailBdeskFeedback');
    if (!bdeskInput || !bdeskSaveBtn) return;

    const savedVal = (bdeskInput.dataset.savedValue || '').trim();
    const currentVal = bdeskInput.value.trim();
    const changed = currentVal !== savedVal;
    bdeskSaveBtn.classList.toggle('hidden', !changed);
    if (changed && bdeskFeedback) {
      bdeskFeedback.classList.add('hidden');
    }
  }

  function toggleEditDetailsForm(forceOpen) {
    const readView = document.getElementById('ticketDetailsReadView');
    const editForm = document.getElementById('editDetailsForm');
    const toggleBtn = document.getElementById('toggleEditDetailsBtn');
    if (!readView || !editForm) return;

    const shouldOpen = typeof forceOpen === 'boolean' ? forceOpen : editForm.classList.contains('hidden');
    editForm.classList.toggle('hidden', !shouldOpen);
    readView.classList.toggle('hidden', shouldOpen);
    if (toggleBtn) {
      const span = toggleBtn.querySelector('span');
      if (span) span.textContent = shouldOpen ? 'Fechar edição' : 'Editar dados';
    }
  }

  function initGlobalEvents() {
    document.addEventListener('click', (e) => {
      if (e.target.closest('#tabNotesBtn')) {
        setDetailTab('notes');
        return;
      }
      if (e.target.closest('#tabLogsBtn')) {
        setDetailTab('logs');
        return;
      }

      if (e.target.closest('#toggleEditDetailsBtn')) {
        toggleEditDetailsForm();
        return;
      }
      if (e.target.closest('#cancelEditDetailsBtn')) {
        toggleEditDetailsForm(false);
        return;
      }

      const copyBtn = e.target.closest('[data-copy-text]');
      if (copyBtn) {
        const text = copyBtn.getAttribute('data-copy-text') || '';
        if (text && navigator.clipboard) {
          navigator.clipboard.writeText(text).then(() => {
            const old = copyBtn.textContent;
            copyBtn.textContent = 'Copiada!';
            setTimeout(() => (copyBtn.textContent = old), 1800);
          });
        }
        return;
      }

      const selectImagesBtn = e.target.closest('#selectNoteImagesBtn');
      if (selectImagesBtn) {
        if (selectImagesBtn.disabled) return;
        const noteImageInput = document.getElementById('noteImageInput');
        if (noteImageInput) noteImageInput.click();
        return;
      }

      const thumbBtn = e.target.closest('.note-attachment-thumb');
      if (thumbBtn) {
        openImageLightbox(
          thumbBtn.getAttribute('data-lightbox-src'),
          thumbBtn.getAttribute('data-lightbox-name')
        );
        return;
      }

      const bulkMark = e.target.closest('[data-bulk-mark]');
      if (bulkMark) {
        const checked = bulkMark.dataset.bulkMark === 'all';
        document.querySelectorAll('#bulkCloseForm input[name="ticket_id"]').forEach((cb) => {
          cb.checked = checked;
        });
        return;
      }

      const closeTarget = e.target.closest('[data-close-modal]');
      if (closeTarget) {
        closeModalContainer(closeTarget.getAttribute('data-close-modal'));
        return;
      }

      // Clicar no fundo escuro não fecha os modais: quem estava registrando ou editando
      // um chamado perderia o que digitou. Eles fecham pelo X, pelo Cancelar ou pelo Esc.

      const kpiBtn = e.target.closest('.kpi-card[data-filter-status]');
      if (kpiBtn) {
        // Cartão de KPI: marca só o grupo correspondente no filtro de Status
        // ("ALL" = nenhum marcado) e consulta pelo form, com os demais filtros.
        const form = document.getElementById('filtersForm');
        const statusMulti = form && form.querySelector('#statusFilter.ark-multi');
        if (!statusMulti) return;
        const status = kpiBtn.getAttribute('data-filter-status') || 'ALL';
        setMultiValues(statusMulti, status === 'ALL' ? [] : [status]);
        closeAllMultiPanels();
        htmx.trigger(form, 'change');
        return;
      }

      if (e.target.closest('#clearFiltersBtn, [data-ark-clear-filters]')) {
        const form = document.getElementById('filtersForm');
        if (!form) return;
        ['searchInput', 'dateFromFilter', 'dateToFilter'].forEach((id) => {
          const inp = document.getElementById(id);
          if (inp) inp.value = '';
        });
        const bdeskSel = document.getElementById('bdeskFilter');
        if (bdeskSel) bdeskSel.value = 'ALL';
        closeAllMultiPanels();
        form.querySelectorAll('.ark-multi').forEach((root) => setMultiValues(root, []));
        const sortSel = document.getElementById('sortFilter');
        if (sortSel) sortSel.value = 'newest';
        htmx.trigger(form, 'filterReset');
        return;
      }

      if (e.target.id === 'csvSelectAllBtn') {
        document.querySelectorAll('.csv-col-checkbox').forEach((cb) => (cb.checked = true));
      } else if (e.target.id === 'csvSelectNoneBtn') {
        document.querySelectorAll('.csv-col-checkbox').forEach((cb) => (cb.checked = false));
      } else if (e.target.id === 'csvSelectDefaultBtn') {
        document.querySelectorAll('.csv-col-checkbox').forEach((cb) => {
          cb.checked = cb.dataset.default === '1';
        });
      }
    });

    document.addEventListener('input', (e) => {
      if (e.target && e.target.id === 'detailBdeskInput') {
        syncBdeskButtonState();
      }
    });

    document.addEventListener('change', (e) => {
      const target = e.target;
      if (!target) return;

      if (target.id === 'noteImageInput') {
        if (target.files && target.files.length > 0) {
          addIncomingNoteFiles(target.files);
        }
        return;
      }

      if (target.id === 'detailStatusSelect') {
        const statusForm = document.getElementById('detailStatusForm');
        if (!statusForm) return;
        const oldStatus = target.dataset.currentStatus || '';
        const newStatus = target.value;
        const protocol = target.dataset.protocol || '';
        if (oldStatus === newStatus) return;

        openConfirmModal({
          title: 'Confirmar alteração de status',
          message: `Deseja alterar o status do chamado ${protocol} de "${oldStatus}" para "${newStatus}"?`,
          onConfirm: () => {
            htmx.trigger(statusForm, 'confirmedSubmit');
          },
          onCancel: () => {
            target.value = oldStatus;
          },
        });
      }
    });

    document.addEventListener(
      'submit',
      (e) => {
        const form = e.target;
        if (!form) return;

        if (form.classList && form.classList.contains('reset-password-form')) {
          e.preventDefault();
          e.stopPropagation();
          const uName = form.dataset.userName || '';
          const uEmail = form.dataset.userEmail || '';
          openConfirmModal({
            title: 'Confirmar reset de senha',
            message: `Deseja gerar uma nova senha aleatória para "${uName}" (${uEmail})? A senha atual deixará de funcionar imediatamente.`,
            onConfirm: () => {
              htmx.trigger(form, 'confirmedSubmit');
            },
          });
          return;
        }

        if (!form.id) return;

        if (form.id === 'assignToMeForm') {
          e.preventDefault();
          e.stopPropagation();
          const protocol = form.dataset.protocol || '';
          const prevAssignee = form.dataset.prevAssignee || 'Não atribuído';
          const status = form.dataset.status || '';
          const userName = form.dataset.userName || '';
          const actionTitle = form.dataset.actionTitle || 'Confirmar atribuição';

          openConfirmModal({
            title: actionTitle,
            message: `Deseja atribuir o chamado ${protocol} para ${userName} (responsável atual: ${prevAssignee})? O status atual (${status}) será mantido.`,
            onConfirm: () => {
              htmx.trigger(form, 'confirmedSubmit');
            },
          });
          return;
        }

        if (form.id === 'unassignForm') {
          e.preventDefault();
          e.stopPropagation();
          const protocol = form.dataset.protocol || '';
          const status = form.dataset.status || '';
          openConfirmModal({
            title: 'Confirmar desatribuir',
            message: `Deseja sair do chamado ${protocol}? Ele volta para "Não atribuído" e o status atual (${status}) será mantido.`,
            onConfirm: () => {
              htmx.trigger(form, 'confirmedSubmit');
            },
          });
          return;
        }

        if (form.id === 'transferDeptForm') {
          e.preventDefault();
          e.stopPropagation();

          const deptSelect = document.getElementById('transferDeptSelect');
          const feedbackEl = document.getElementById('transferDeptFeedback');
          const targetOption = deptSelect ? deptSelect.options[deptSelect.selectedIndex] : null;
          const targetId = deptSelect ? deptSelect.value.trim() : '';
          const targetName = targetOption ? targetOption.textContent.trim() : '';
          const oldDept = form.dataset.currentDept || '';
          const assigneeName = form.dataset.assigneeName || '';
          const protocol = form.dataset.protocol || '';

          if (!targetId) {
            if (feedbackEl) {
              feedbackEl.textContent = 'Selecione um departamento de destino.';
              feedbackEl.classList.remove('hidden');
            }
            return;
          }
          if (feedbackEl) feedbackEl.classList.add('hidden');

          openConfirmModal({
            title: 'Confirmar transferência de departamento',
            message: `Deseja transferir o chamado ${protocol} de "${oldDept}" para "${targetName}"? O responsável "${assigneeName}" será desassociado.`,
            onConfirm: () => {
              htmx.trigger(form, 'confirmedSubmit');
            },
          });
          return;
        }

        if (form.id === 'closeTicketForm') {
          e.preventDefault();
          e.stopPropagation();

          const normInput = document.getElementById('normalizationDateInput');
          const classSelect = document.getElementById('closureClassificationSelect');
          const feedbackEl = document.getElementById('closeTicketFeedback');
          const protocol = form.dataset.protocol || '';

          const normVal = normInput ? normInput.value.trim() : '';
          const classVal = classSelect ? classSelect.value.trim() : '';
          const className =
            classSelect && classSelect.selectedIndex >= 0
              ? classSelect.options[classSelect.selectedIndex].textContent.trim()
              : '';

          if (!normVal) {
            if (feedbackEl) {
              feedbackEl.textContent = 'Informe a Data de normalização antes de encerrar o chamado.';
              feedbackEl.classList.remove('hidden');
            }
            if (normInput) normInput.focus();
            return;
          }

          if (!classVal) {
            if (feedbackEl) {
              feedbackEl.textContent = 'Selecione a Classificação de encerramento antes de encerrar o chamado.';
              feedbackEl.classList.remove('hidden');
            }
            if (classSelect) classSelect.focus();
            return;
          }

          if (feedbackEl) feedbackEl.classList.add('hidden');

          const [dPart, tPart] = normVal.split('T');
          const [yyyy, mm, dd] = (dPart || '').split('-');
          const formattedNorm = yyyy && mm && dd ? `${dd}/${mm}/${yyyy} ${tPart || ''}`.trim() : normVal;

          openConfirmModal({
            title: 'Confirmar encerramento do chamado',
            message: `Deseja encerrar o chamado ${protocol} com Data de normalização "${formattedNorm}" e Classificação "${className}"? Após encerrado, o chamado não poderá mais receber novas anotações, alterar status, inserir/alterar Ticket Bdesk ou ser transferido.`,
            onConfirm: () => {
              htmx.trigger(form, 'confirmedSubmit');
            },
          });
          return;
        }

        if (form.id === 'bulkCloseForm') {
          e.preventDefault();
          e.stopPropagation();
          const total = form.querySelectorAll('input[name="ticket_id"]:checked').length;
          const errorEl = form.querySelector('#bulkCloseError');
          if (errorEl) errorEl.classList.toggle('hidden', total > 0);
          if (!total) return;
          openConfirmModal({
            title: 'Confirmar encerramento em lote',
            message: `Encerrar ${total} chamado(s) do Zabbix? O encerramento é definitivo.`,
            onConfirm: () => {
              htmx.trigger(form, 'confirmedSubmit');
            },
          });
          return;
        }

        if (form.id === 'ticketOpeningForm') {
          e.preventDefault();
          e.stopPropagation();
          const blocking = form.dataset.action === 'block';
          openConfirmModal({
            title: blocking ? 'Bloquear a abertura de chamados' : 'Liberar a abertura de chamados',
            message: blocking
              ? 'Bloquear a abertura? Ninguém conseguirá abrir chamado novo, nem pela tela nem pelo Zabbix. Os chamados existentes continuam como estão.'
              : 'Liberar a abertura? Os usuários voltam a abrir chamados e o Zabbix volta a abrir chamado nos problemas.',
            onConfirm: () => {
              htmx.trigger(form, 'confirmedSubmit');
            },
          });
          return;
        }

        if (form.id === 'deleteTicketForm') {
          e.preventDefault();
          e.stopPropagation();
          const protocol = form.dataset.protocol || '';
          openConfirmModal({
            title: 'Confirmar exclusão do chamado',
            message: `Tem certeza que deseja excluir o chamado ${protocol}? Ele será removido da fila e dos indicadores.`,
            onConfirm: () => {
              htmx.trigger(form, 'confirmedSubmit');
            },
          });
          return;
        }

        if (form.id === 'addNoteForm') {
          const noteInput = document.getElementById('noteInput');
          const textVal = noteInput ? noteInput.value.trim() : '';
          if (!textVal && notePendingFiles.length === 0) {
            e.preventDefault();
            e.stopPropagation();
            showNoteError('Escreva uma anotação ou anexe pelo menos um arquivo antes de salvar.');
          }
        }
      },
      true
    );

    document.addEventListener('paste', (e) => {
      if (!e.target || e.target.id !== 'noteInput' || e.target.disabled) return;
      const items = e.clipboardData && e.clipboardData.items ? Array.from(e.clipboardData.items) : [];
      const files = items
        .filter((item) => item.kind === 'file')
        .map((item) => item.getAsFile())
        .filter(Boolean);
      if (files.length > 0) {
        e.preventDefault();
        addIncomingNoteFiles(files);
      }
    });

    document.addEventListener('dragover', (e) => {
      const noteForm = e.target && e.target.closest ? e.target.closest('#addNoteForm') : null;
      if (!noteForm) return;
      const noteInput = document.getElementById('noteInput');
      if (noteInput && noteInput.disabled) return;
      e.preventDefault();
      noteForm.classList.add('ring-2', 'ring-brand-500');
    });

    document.addEventListener('dragleave', (e) => {
      const noteForm = e.target && e.target.closest ? e.target.closest('#addNoteForm') : null;
      if (!noteForm) return;
      noteForm.classList.remove('ring-2', 'ring-brand-500');
    });

    document.addEventListener('drop', (e) => {
      const noteForm = e.target && e.target.closest ? e.target.closest('#addNoteForm') : null;
      if (!noteForm) return;
      noteForm.classList.remove('ring-2', 'ring-brand-500');
      const noteInput = document.getElementById('noteInput');
      if (noteInput && noteInput.disabled) return;
      e.preventDefault();
      if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files.length > 0) {
        addIncomingNoteFiles(e.dataTransfer.files);
      }
    });

    document.addEventListener('keydown', (e) => {
      if (e.key !== 'Escape') return;

      // Menu lateral aberto como drawer (celular/tablet): o Esc fecha só ele.
      if (document.documentElement.classList.contains('ark-sb-open')) {
        setDrawerOpen(false);
        return;
      }

      const lightbox = document.getElementById('imageLightboxModal');
      if (lightbox && !lightbox.classList.contains('hidden')) {
        closeImageLightbox();
        return;
      }

      const confirmModal = document.getElementById('confirmModal');
      if (confirmModal && !confirmModal.classList.contains('hidden')) {
        closeConfirmModal(true);
        return;
      }

      closeModalContainer('passwordModalContainer');
      closeModalContainer('exportModalContainer');
      closeModalContainer('bulkCloseModalContainer');
      closeModalContainer('ticketOpeningModalContainer');
      closeModalContainer('usersModalContainer');
      closeModalContainer('newTicketModalContainer');
      closeModalContainer('detailModalContainer');
    });

    document.body.addEventListener('closeNewTicketModal', () => {
      // Adia a remoção: o htmx ainda dispara outros eventos no formulário de abertura
      // logo depois deste; removê-lo agora faria esses eventos não chegarem ao body.
      window.setTimeout(() => closeModalContainer('newTicketModalContainer'), 0);
    });

    document.body.addEventListener('closeDetailModal', () => {
      closeModalContainer('detailModalContainer');
    });

    document.body.addEventListener('arkTriggerDownload', (e) => {
      const url = e.detail && (typeof e.detail === 'string' ? e.detail : e.detail.value);
      if (!url) return;
      const link = document.createElement('a');
      link.href = url;
      link.setAttribute('download', '');
      link.style.display = 'none';
      document.body.appendChild(link);
      link.click();
      link.remove();
    });

    document.body.addEventListener('htmx:afterSettle', (e) => {
      const target = e.detail && e.detail.target;
      if (target && target.id === 'detailModalContainer') {
        notePendingFiles = [];
        syncBdeskButtonState();
      }
    });
  }

  /* ---------- Layout: sidebar retrátil (desktop) e drawer (celular/tablet) ---------- */

  const SIDEBAR_KEY = 'ARK_sidebar_v1';
  const MORE_FILTERS_KEY = 'ARK_more_filters_v1';
  const DESKTOP_MQ = window.matchMedia ? window.matchMedia('(min-width: 1024px)') : null;

  function isDesktopLayout() {
    return DESKTOP_MQ ? DESKTOP_MQ.matches : true;
  }

  function syncCollapseButton() {
    const btn = document.getElementById('sidebarCollapseBtn');
    if (!btn) return;
    const collapsed = document.documentElement.classList.contains('ark-sb-collapsed');
    btn.setAttribute('aria-expanded', String(!collapsed));
    btn.title = collapsed ? 'Expandir menu' : 'Recolher menu';
    const label = btn.querySelector('.ark-sb-label');
    if (label) label.textContent = collapsed ? 'Expandir menu' : 'Recolher menu';
  }

  function setDrawerOpen(open) {
    const root = document.documentElement;
    const backdrop = document.getElementById('sidebarBackdrop');
    const openBtn = document.getElementById('sidebarOpenBtn');
    root.classList.toggle('ark-sb-open', open);
    if (backdrop) backdrop.hidden = !open;
    if (openBtn) openBtn.setAttribute('aria-expanded', String(open));
    if (open) {
      const first = document.querySelector('#appSidebar #openNewTicketBtn');
      if (first) first.focus();
    } else if (openBtn && document.activeElement && document.activeElement.closest('#appSidebar')) {
      openBtn.focus();
    }
  }

  function initSidebar() {
    const sidebar = document.getElementById('appSidebar');
    if (!sidebar || sidebar.dataset.arkBound) return;
    sidebar.dataset.arkBound = '1';

    syncCollapseButton();

    const collapseBtn = document.getElementById('sidebarCollapseBtn');
    if (collapseBtn) {
      collapseBtn.addEventListener('click', () => {
        const collapsed = document.documentElement.classList.toggle('ark-sb-collapsed');
        try {
          localStorage.setItem(SIDEBAR_KEY, collapsed ? 'collapsed' : 'expanded');
        } catch (e) {}
        syncCollapseButton();
      });
    }

    const openBtn = document.getElementById('sidebarOpenBtn');
    if (openBtn) openBtn.addEventListener('click', () => setDrawerOpen(true));
    const closeBtn = document.getElementById('sidebarCloseBtn');
    if (closeBtn) closeBtn.addEventListener('click', () => setDrawerOpen(false));
    const backdrop = document.getElementById('sidebarBackdrop');
    if (backdrop) backdrop.addEventListener('click', () => setDrawerOpen(false));

    // No drawer, escolher um item (abre um modal) fecha o menu.
    sidebar.addEventListener('click', (e) => {
      if (isDesktopLayout()) return;
      if (e.target.closest('.ark-sb-item:not(#themeToggleBtn), #openNewTicketBtn')) {
        setDrawerOpen(false);
      }
    });

    if (DESKTOP_MQ && DESKTOP_MQ.addEventListener) {
      DESKTOP_MQ.addEventListener('change', (ev) => {
        if (ev.matches) setDrawerOpen(false);
      });
    }
  }

  /* ---------- Filtros: painel "Mais filtros", contador e KPI ativo ---------- */

  function countSecondaryFilters() {
    const panel = document.getElementById('moreFiltersPanel');
    if (!panel) return 0;
    let count = 0;
    panel.querySelectorAll('.ark-multi').forEach((root) => {
      if (root.querySelector('input[type="checkbox"]:checked')) count += 1;
    });
    const bdesk = document.getElementById('bdeskFilter');
    if (bdesk && bdesk.value && bdesk.value !== 'ALL') count += 1;
    ['dateFromFilter', 'dateToFilter'].forEach((id) => {
      const inp = document.getElementById(id);
      if (inp && inp.value) count += 1;
    });
    return count;
  }

  function setMoreFiltersOpen(open, persist) {
    const panel = document.getElementById('moreFiltersPanel');
    const btn = document.getElementById('moreFiltersBtn');
    if (!panel || !btn) return;
    panel.classList.toggle('hidden', !open);
    panel.classList.toggle('grid', open);
    btn.setAttribute('aria-expanded', String(open));
    if (persist) {
      try {
        localStorage.setItem(MORE_FILTERS_KEY, open ? 'open' : 'closed');
      } catch (e) {}
    }
  }

  function syncFilterIndicators() {
    const badge = document.getElementById('moreFiltersCount');
    if (badge) {
      const n = countSecondaryFilters();
      badge.textContent = n ? String(n) : '';
      badge.classList.toggle('hidden', !n);
      badge.setAttribute('aria-label', n ? `${n} filtro(s) ativo(s)` : '');
    }

    // KPI que corresponde ao filtro de status atual fica marcado.
    const statusMulti = document.querySelector('#filtersForm #statusFilter.ark-multi');
    if (!statusMulti) return;
    const checked = Array.from(statusMulti.querySelectorAll('input[type="checkbox"]:checked')).map((cb) => cb.value);
    const current = checked.length === 0 ? 'ALL' : checked.length === 1 ? checked[0] : null;
    document.querySelectorAll('.kpi-card[data-filter-status]').forEach((btn) => {
      btn.setAttribute('aria-pressed', String(btn.getAttribute('data-filter-status') === current));
    });
  }

  function initFiltersPanel() {
    const btn = document.getElementById('moreFiltersBtn');
    if (!btn || btn.dataset.arkBound) return;
    btn.dataset.arkBound = '1';

    let open = false;
    try {
      open = localStorage.getItem(MORE_FILTERS_KEY) === 'open';
    } catch (e) {}
    // Filtro secundário ativo (ex.: veio da URL) nunca fica escondido.
    if (countSecondaryFilters() > 0) open = true;
    setMoreFiltersOpen(open, false);

    btn.addEventListener('click', () => {
      const panel = document.getElementById('moreFiltersPanel');
      setMoreFiltersOpen(panel ? panel.classList.contains('hidden') : false, true);
    });

    const form = document.getElementById('filtersForm');
    if (form) {
      form.addEventListener('change', syncFilterIndicators);
      form.addEventListener('filterReset', syncFilterIndicators);
    }
    document.body.addEventListener('htmx:afterSettle', syncFilterIndicators);
    syncFilterIndicators();
  }

  /* ---------- Atalhos de teclado ---------- */

  function isTypingTarget(el) {
    if (!el) return false;
    if (el.isContentEditable) return true;
    const tag = el.tagName;
    return tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT';
  }

  function initShortcuts() {
    document.addEventListener('keydown', (e) => {
      // Ctrl/⌘ + Enter registra o novo chamado.
      if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
        const form = e.target && e.target.closest ? e.target.closest('#newTicketForm') : null;
        if (form) {
          e.preventDefault();
          if (typeof form.requestSubmit === 'function') form.requestSubmit();
          else htmx.trigger(form, 'submit');
        }
        return;
      }

      if (e.ctrlKey || e.metaKey || e.altKey || e.repeat) return;
      if (isTypingTarget(e.target) || isAnyModalOpen()) return;
      if (document.querySelector('.ark-multi-panel:not(.hidden)')) return;

      if (e.key === 'n' || e.key === 'N') {
        const btn = document.getElementById('openNewTicketBtn');
        if (btn) {
          e.preventDefault();
          setDrawerOpen(false);
          btn.click();
        }
      } else if (e.key === '/') {
        const search = document.getElementById('searchInput');
        if (search) {
          e.preventDefault();
          search.focus();
          search.select();
        }
      }
    });
  }

  // ---- Visão Geral (página /visao-geral/) ----
  // Dica dos gráficos: um único balão que segue o mouse ou o foco do teclado sobre
  // qualquer elemento com data-tip. Texto entra via textContent (nomes vêm do banco).
  function initOverview() {
    const form = document.getElementById('overviewFilters');
    if (!form) return;
    const tip = document.getElementById('arkVizTip');

    const showTip = (el, x, y) => {
      if (!tip) return;
      tip.textContent = el.getAttribute('data-tip') || '';
      tip.hidden = false;
      const rect = tip.getBoundingClientRect();
      let left = x + 14;
      let top = y + 14;
      if (left + rect.width > window.innerWidth - 8) left = x - rect.width - 14;
      if (top + rect.height > window.innerHeight - 8) top = y - rect.height - 14;
      tip.style.left = `${Math.max(8, left)}px`;
      tip.style.top = `${Math.max(8, top)}px`;
    };
    const hideTip = () => { if (tip) tip.hidden = true; };

    document.addEventListener('pointermove', (e) => {
      const el = e.target.closest && e.target.closest('#overviewContent [data-tip]');
      if (el) showTip(el, e.clientX, e.clientY);
      else hideTip();
    });
    document.addEventListener('focusin', (e) => {
      const el = e.target.closest && e.target.closest('#overviewContent [data-tip]');
      if (!el) return hideTip();
      const r = el.getBoundingClientRect();
      showTip(el, r.left + Math.min(r.width / 2, 160), r.top + r.height / 2);
    });
    document.addEventListener('scroll', hideTip, true);
    document.body.addEventListener('htmx:beforeSwap', hideTip);

    // Atalhos de período: preenchem as datas e disparam o filtro.
    const fromInput = document.getElementById('ovDateFrom');
    const toInput = document.getElementById('ovDateTo');
    const syncPresets = () => {
      form.querySelectorAll('[data-period-from]').forEach((btn) => {
        const on = btn.getAttribute('data-period-from') === fromInput.value
          && btn.getAttribute('data-period-to') === toInput.value;
        btn.setAttribute('aria-pressed', on ? 'true' : 'false');
      });
    };
    form.addEventListener('click', (e) => {
      const btn = e.target.closest('[data-period-from]');
      if (!btn) return;
      fromInput.value = btn.getAttribute('data-period-from');
      toInput.value = btn.getAttribute('data-period-to');
      syncPresets();
      htmx.trigger(form, 'change');
    });
    form.addEventListener('change', syncPresets);
  }

  document.addEventListener('DOMContentLoaded', () => {
    initThemeToggle();
    initStaticModals();
    initGlobalEvents();
    initMultiSelect();
    initQueueAutoRefresh();
    initSidebar();
    initFiltersPanel();
    initShortcuts();
    initOverview();
  });

  window.arkUI = {
    openImageLightbox,
    closeImageLightbox,
    setDetailTab,
    refreshQueue,
  };
})();
