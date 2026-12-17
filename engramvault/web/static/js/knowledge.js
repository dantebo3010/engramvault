        function getCategoryDisplayName(cat) {
            const key = `cat_${cat}`;
            const localized = tr(key, null);
            if (localized && localized !== key) return localized;
            const fallbackMap = {
                'audiocassette': 'Audio Cassettes',
                'audio_interface': 'Audio Interfaces',
                'hardware_deck': 'Decks & Recorders',
                'software': 'Software & Code',
                'project': 'Projects',
                'homelab': 'Homelab & Infra',
                'cooking': 'Cooking',
                'hardware': 'Hardware',
                'general': 'General'
            };
            if (fallbackMap[cat]) return fallbackMap[cat];
            return cat.split('_').map(w => w.charAt(0).toUpperCase() + w.slice(1)).join(' ');
        }

        async function loadCategories() {
            try {
                const res = await fetch('/api/categories');
                if (!res.ok) return;
                const cats = await res.json();
                if (!Array.isArray(cats)) return;
                loadedCategories = cats;

                const filterSel = document.getElementById('entity-cat-filter');
                if (filterSel) {
                    const curVal = filterSel.value;
                    let opts = `<option value="" data-i18n="cat_all">${tr('cat_all', 'All categories')}</option>`;
                    cats.forEach(c => {
                        const lbl = getCategoryDisplayName(c);
                        const sel = c === curVal ? 'selected' : '';
                        opts += `<option value="${escapeHtml(c)}" ${sel}>${escapeHtml(lbl)}</option>`;
                    });
                    filterSel.innerHTML = opts;
                }

                const modalSel = document.getElementById('new-stmt-cat');
                if (modalSel) {
                    const curVal = modalSel.value;
                    let opts = '';
                    cats.forEach(c => {
                        const lbl = getCategoryDisplayName(c);
                        const sel = c === curVal ? 'selected' : '';
                        opts += `<option value="${escapeHtml(c)}" ${sel}>${escapeHtml(lbl)}</option>`;
                    });
                    modalSel.innerHTML = opts;
                }
            } catch (e) {
                console.error('Failed to load categories:', e);
            }
        }

        async function loadEntities() {
            if (loadedCategories.length === 0) {
                await loadCategories();
            }
            const cat = document.getElementById('entity-cat-filter').value;
            const url = cat ? `/api/entities?category=${cat}` : '/api/entities';
            const res = await fetch(url);
            const data = await res.json();

            const c = document.getElementById('entities-container');
            c.innerHTML = '';
            if (data.length === 0) {
                c.innerHTML = `<p class="text-xs text-slate-500 col-span-3">${tr('no_entities', 'No extracted entities yet.')}</p>`;
                return;
            }

            data.forEach(e => {
                const card = document.createElement('div');
                card.className = 'glass-panel p-4 rounded-xl border border-cardborder space-y-3';
                let stmtsHtml = '';

                (e.statements || []).forEach(s => {
                    const badgeClass = s.statement_type === 'FACT' ? 'badge-fact hover:bg-emerald-500/30' : 'badge-claim hover:bg-indigo-500/30';
                    const currColor = s.is_current ? 'text-emerald-400' : 'text-slate-500';
                    const currText = s.is_current ? `● ${tr('stmt_current', 'CURRENT')}` : `○ ${tr('stmt_past', 'PAST')}`;

                    let conflictHtml = '';
                    if (s.conflict_json) {
                        try {
                            const cObj = typeof s.conflict_json === 'string' ? JSON.parse(s.conflict_json) : s.conflict_json;
                            if (cObj && cObj.has_conflict) {
                                const badgeType = cObj.conflict_type === 'SUPERSEDES' ? 'bg-cyan-500/20 text-cyan-300 border-cyan-500/30' : 'bg-amber-500/20 text-amber-300 border-amber-500/30';
                                const iconStr = cObj.conflict_type === 'SUPERSEDES' ? '🔄' : '⚠️';
                                conflictHtml = `
                                <div class="mt-1.5 text-[10px] px-2 py-1 rounded border ${badgeType} flex items-center gap-1.5">
                                    <span>${iconStr} <strong>${escapeHtml(cObj.conflict_type || 'CONFLITTO')}:</strong></span>
                                    <span class="truncate" title="${escapeHtml(cObj.explanation || '')}">${escapeHtml(cObj.explanation || cObj.conflicting_summary || '')}</span>
                                </div>`;
                            }
                        } catch(err) {}
                    }
                    
                    stmtsHtml += `
                    <div class="text-xs p-2.5 rounded-lg bg-[#10141d] border border-cardborder/50 group relative">
                        <div class="flex items-center justify-between mb-1.5">
                            <button onclick="toggleStatementType('${s.id}', '${s.statement_type}')" title="Click to toggle FACT/CLAIM"
                                    class="px-1.5 py-0.5 rounded text-[10px] font-bold uppercase transition cursor-pointer ${badgeClass}">
                                ${s.statement_type} ⇄
                            </button>
                            <div class="flex items-center gap-2">
                                <button onclick="toggleStatementStatus('${s.id}', ${s.is_current})" title="Click to toggle active/past status"
                                        class="${currColor} font-mono text-[10px] hover:underline cursor-pointer">
                                    ${currText}
                                </button>
                                <button onclick="deleteStatement('${s.id}')" title="Delete statement"
                                        class="text-slate-500 hover:text-rose-400 transition p-0.5" title="Delete statement">
                                    ${svgIcon('x', 'w-3 h-3')}
                                </button>
                            </div>
                        </div>
                        <div class="text-slate-200"><strong>${escapeHtml(s.predicate)}:</strong> ${escapeHtml(s.object)}</div>
                        ${conflictHtml}
                        <div class="text-[10px] text-slate-500 mt-1 flex justify-between">
                            <span>${s.conversation_title ? tr('source_prefix', 'Source:') + ' ' + escapeHtml(s.conversation_title) : escapeHtml(s.notes || '')}</span>
                            <span>${escapeHtml((s.valid_from || '').slice(0, 10))}</span>
                        </div>
                    </div>`;
                });

                card.innerHTML = `
                    <div class="flex items-center justify-between">
                        <h4 class="font-bold text-white text-sm flex items-center gap-1.5">
                            <span>${escapeHtml(e.name)}</span>
                        </h4>
                        <div class="flex items-center gap-1">
                            <span class="text-[10px] px-2 py-0.5 rounded bg-slate-800 text-slate-400 uppercase font-mono">${escapeHtml(e.category)}</span>
                            <button onclick="deleteEntity('${escapeHtml(e.id)}', '${escapeHtml(e.name)}')" title="Delete entity" class="text-slate-500 hover:text-rose-400 p-0.5">${svgIcon('x', 'w-3 h-3')}</button>
                        </div>
                    </div>
                    <div class="space-y-2">${stmtsHtml || `<span class="text-xs text-slate-500">${tr('no_statements', 'No statements recorded')}</span>`}</div>
                `;
                c.appendChild(card);
            });
        }

        async function toggleStatementType(stmtId, currentType) {
            const newType = currentType === 'FACT' ? 'CLAIM' : 'FACT';
            const res = await fetch(`/api/statements/${stmtId}`, {
                method: 'PATCH',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ statement_type: newType })
            });
            if (res.ok) {
                fetchStats();
                loadEntities();
            }
        }

        async function toggleStatementStatus(stmtId, currentStatus) {
            const newStatus = currentStatus ? 0 : 1;
            const res = await fetch(`/api/statements/${stmtId}`, {
                method: 'PATCH',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ is_current: newStatus })
            });
            if (res.ok) {
                loadEntities();
            }
        }

        async function deleteStatement(stmtId) {
            if (!confirm(tr('confirm_delete_stmt', 'Delete this fact/claim?'))) return;
            const res = await fetch(`/api/statements/${stmtId}`, { method: 'DELETE' });
            if (res.ok) {
                fetchStats();
                loadEntities();
                loadTimeline();
            }
        }

        async function deleteEntity(entityId, name) {
            if (!confirm(`${tr('confirm_delete_entity', 'Delete entity')} "${name}"?`)) return;
            const res = await fetch(`/api/entities/${entityId}`, { method: 'DELETE' });
            if (res.ok) {
                fetchStats();
                loadEntities();
            }
        }

        function openNewStatementModal() {
            loadCategories();
            document.getElementById('statement-modal').classList.remove('hidden');
        }

        async function handleCreateStatement(e) {
            e.preventDefault();
            const subject = document.getElementById('new-stmt-subject').value.trim();
            const predicate = document.getElementById('new-stmt-predicate').value.trim();
            const object = document.getElementById('new-stmt-object').value.trim();
            const statement_type = document.getElementById('new-stmt-type').value;
            const entity_category = document.getElementById('new-stmt-cat').value;

            const res = await fetch('/api/statements', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ subject, predicate, object, statement_type, entity_category })
            });
            if (res.ok) {
                closeModal('statement-modal');
                document.getElementById('statement-form').reset();
                fetchStats();
                loadEntities();
            }
        }

        let currentKnowledgeView = 'entities';
        let activeReviewFilter = 'all';

        function switchKnowledgeView(view) {
            currentKnowledgeView = view;
            const btnEntities = document.getElementById('btn-view-entities');
            const btnRelations = document.getElementById('btn-view-relations');
            const btnReview = document.getElementById('btn-view-review');
            const entContainer = document.getElementById('entities-container');
            const relContainer = document.getElementById('relations-container');
            const revContainer = document.getElementById('review-queue-container');
            const btnAddFact = document.getElementById('btn-add-fact');
            const btnAddRel = document.getElementById('btn-add-relation');
            const catFilter = document.getElementById('entity-cat-filter');

            const inactiveCls = 'px-2.5 py-1 rounded-lg text-xs font-semibold bg-slate-800 text-slate-400 border border-transparent hover:text-white transition flex items-center gap-1.5';
            if (btnEntities) btnEntities.className = inactiveCls;
            if (btnRelations) btnRelations.className = inactiveCls;
            if (btnReview) btnReview.className = inactiveCls;
            if (entContainer) entContainer.classList.add('hidden');
            if (relContainer) relContainer.classList.add('hidden');
            if (revContainer) revContainer.classList.add('hidden');
            if (btnAddFact) btnAddFact.classList.add('hidden');
            if (btnAddRel) btnAddRel.classList.add('hidden');
            if (catFilter) catFilter.classList.add('hidden');

            if (view === 'relations') {
                if (btnRelations) btnRelations.className = 'px-2.5 py-1 rounded-lg text-xs font-semibold bg-indigo-600/30 text-indigo-400 border border-indigo-500/30 transition flex items-center gap-1.5';
                if (relContainer) relContainer.classList.remove('hidden');
                if (btnAddRel) btnAddRel.classList.remove('hidden');
                loadRelations();
            } else if (view === 'review') {
                if (btnReview) btnReview.className = 'px-2.5 py-1 rounded-lg text-xs font-semibold bg-amber-600/30 text-amber-300 border border-amber-500/30 transition flex items-center gap-1.5';
                if (revContainer) revContainer.classList.remove('hidden');
                loadReviewQueue(activeReviewFilter);
            } else {
                if (btnEntities) btnEntities.className = 'px-2.5 py-1 rounded-lg text-xs font-semibold bg-emerald-600/30 text-emerald-400 border border-emerald-500/30 transition flex items-center gap-1.5';
                if (entContainer) entContainer.classList.remove('hidden');
                if (btnAddFact) btnAddFact.classList.remove('hidden');
                if (catFilter) catFilter.classList.remove('hidden');
                loadEntities();
            }
        }

        async function loadReviewQueue(filterType = 'all') {
            activeReviewFilter = filterType || 'all';
            const c = document.getElementById('review-queue-container');
            if (!c) return;
            try {
                const url = activeReviewFilter === 'all'
                    ? '/api/curation/review-queue?limit=50'
                    : `/api/curation/review-queue?item_type=${encodeURIComponent(activeReviewFilter)}&limit=50`;
                const res = await fetch(url);
                if (!res.ok) {
                    c.innerHTML = `<div class="glass-panel p-4 rounded-xl text-xs text-rose-400">Impossibile caricare la Review Queue (HTTP ${res.status}).</div>`;
                    return;
                }
                const data = await res.json();
                const counts = data.counts || { conflicts: 0, stale_decisions: 0, low_confidence: 0, total: 0 };
                const badge = document.getElementById('review-queue-badge');
                if (badge) {
                    badge.textContent = String(counts.total || 0);
                    badge.classList.toggle('hidden', !counts.total);
                }

                const filterBar = `
                    <div class="flex flex-wrap items-center gap-2">
                        <button onclick="loadReviewQueue('all')" class="px-2.5 py-1 rounded-lg text-xs font-medium border transition ${activeReviewFilter === 'all' ? 'bg-amber-500/20 text-amber-300 border-amber-500/40' : 'bg-[#10141d] text-slate-400 border-cardborder hover:text-white'}">Tutti (${counts.total})</button>
                        <button onclick="loadReviewQueue('conflict')" class="px-2.5 py-1 rounded-lg text-xs font-medium border transition ${activeReviewFilter === 'conflict' ? 'bg-rose-500/20 text-rose-300 border-rose-500/40' : 'bg-[#10141d] text-slate-400 border-cardborder hover:text-white'}">Conflitti (${counts.conflicts})</button>
                        <button onclick="loadReviewQueue('stale_decision')" class="px-2.5 py-1 rounded-lg text-xs font-medium border transition ${activeReviewFilter === 'stale_decision' ? 'bg-amber-500/20 text-amber-300 border-amber-500/40' : 'bg-[#10141d] text-slate-400 border-cardborder hover:text-white'}">Decisioni Stale (${counts.stale_decisions})</button>
                        <button onclick="loadReviewQueue('low_confidence')" class="px-2.5 py-1 rounded-lg text-xs font-medium border transition ${activeReviewFilter === 'low_confidence' ? 'bg-indigo-500/20 text-indigo-300 border-indigo-500/40' : 'bg-[#10141d] text-slate-400 border-cardborder hover:text-white'}">Bassa Confidenza (${counts.low_confidence})</button>
                    </div>
                `;

                const items = data.items || [];
                if (items.length === 0) {
                    c.innerHTML = `${filterBar}<div class="glass-panel p-8 rounded-xl text-center text-xs text-slate-400">Nessun elemento da revisionare in questa coda.</div>`;
                    return;
                }

                const cards = items.map(item => {
                    const safeId = escapeHtml(item.id);
                    const typeMap = {
                        conflict: { label: 'CONFLITTO', cls: 'bg-rose-500/15 text-rose-300 border-rose-500/30' },
                        stale_decision: { label: 'DECISIONE STALE', cls: 'bg-amber-500/15 text-amber-300 border-amber-500/30' },
                        low_confidence: { label: 'BASSA CONFIDENZA', cls: 'bg-indigo-500/15 text-indigo-300 border-indigo-500/30' }
                    };
                    const meta = typeMap[item.item_type] || { label: escapeHtml(item.item_type), cls: 'bg-slate-700 text-slate-200 border-slate-600' };
                    let actions = '';
                    if (item.item_type === 'conflict') {
                        actions = `
                            <button onclick="resolveReviewConflict('${safeId}')" class="px-2.5 py-1 rounded-lg text-[11px] font-medium bg-emerald-600/20 text-emerald-300 border border-emerald-500/30 hover:bg-emerald-600/30 transition">Risolvi conflitto</button>
                            <button onclick="archiveReviewStatement('${safeId}')" class="px-2.5 py-1 rounded-lg text-[11px] font-medium bg-slate-800 text-slate-300 border border-cardborder hover:text-white transition">Archivia (PAST)</button>
                        `;
                    } else if (item.item_type === 'stale_decision') {
                        actions = `
                            <button onclick="updateReviewDecision('${safeId}', 'ADOPTED')" class="px-2.5 py-1 rounded-lg text-[11px] font-medium bg-emerald-600/20 text-emerald-300 border border-emerald-500/30 hover:bg-emerald-600/30 transition">Adotta</button>
                            <button onclick="updateReviewDecision('${safeId}', 'ABANDONED')" class="px-2.5 py-1 rounded-lg text-[11px] font-medium bg-rose-600/20 text-rose-300 border border-rose-500/30 hover:bg-rose-600/30 transition">Abbandona</button>
                        `;
                    } else {
                        actions = `
                            <button onclick="promoteReviewStatement('${safeId}')" class="px-2.5 py-1 rounded-lg text-[11px] font-medium bg-emerald-600/20 text-emerald-300 border border-emerald-500/30 hover:bg-emerald-600/30 transition">Promuovi a FACT</button>
                            <button onclick="archiveReviewStatement('${safeId}')" class="px-2.5 py-1 rounded-lg text-[11px] font-medium bg-slate-800 text-slate-300 border border-cardborder hover:text-white transition">Archivia (PAST)</button>
                        `;
                    }
                    return `
                        <div class="glass-panel p-4 rounded-xl border border-cardborder flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                            <div class="space-y-1 min-w-0">
                                <div class="flex items-center gap-2">
                                    <span class="px-2 py-0.5 rounded text-[10px] font-bold uppercase border ${meta.cls}">${meta.label}</span>
                                    <span class="text-xs font-semibold text-white truncate">${escapeHtml(item.title || '')}</span>
                                    <span class="text-[10px] text-slate-500 font-mono">${escapeHtml((item.created_at || '').slice(0, 10))}</span>
                                </div>
                                <p class="text-xs text-slate-300">${escapeHtml(item.detail || '')}</p>
                            </div>
                            <div class="flex items-center gap-2 shrink-0">${actions}</div>
                        </div>
                    `;
                }).join('');

                c.innerHTML = `${filterBar}<div class="space-y-2.5">${cards}</div>`;
            } catch (err) {
                console.error('Review queue error:', err);
            }
        }

        async function resolveReviewConflict(stmtId) {
            const res = await fetch(`/api/statements/${encodeURIComponent(stmtId)}`, {
                method: 'PATCH',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ conflict_json: '' })
            });
            if (res.ok) loadReviewQueue(activeReviewFilter);
        }

        async function archiveReviewStatement(stmtId) {
            const res = await fetch(`/api/statements/${encodeURIComponent(stmtId)}`, {
                method: 'PATCH',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ is_current: 0 })
            });
            if (res.ok) loadReviewQueue(activeReviewFilter);
        }

        async function promoteReviewStatement(stmtId) {
            const res = await fetch(`/api/statements/${encodeURIComponent(stmtId)}`, {
                method: 'PATCH',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ statement_type: 'FACT' })
            });
            if (res.ok) loadReviewQueue(activeReviewFilter);
        }

        async function updateReviewDecision(decId, newStatus) {
            const res = await fetch(`/api/decisions/${encodeURIComponent(decId)}`, {
                method: 'PATCH',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ status: newStatus })
            });
            if (res.ok) loadReviewQueue(activeReviewFilter);
        }

        async function loadRelations() {
            const res = await fetch('/api/relations?limit=150');
            const data = await res.json();
            const c = document.getElementById('relations-container');
            if (!c) return;
            c.innerHTML = '';

            if (!data || data.length === 0) {
                c.innerHTML = `<div class="col-span-3 text-center py-10 text-xs text-slate-500">
                    <div class="flex items-center justify-center gap-2 mb-1">${svgIcon('network', 'w-5 h-5 text-indigo-400')} <span>Nessuna relazione semantica ancora estratta.</span></div>
                    Usa il pulsante <strong>"+ Nuova Relazione"</strong> o avvia l'arricchimento batch per popolare il grafo.
                </div>`;
                return;
            }

            data.forEach(r => {
                const card = document.createElement('div');
                card.className = 'glass-panel p-3.5 rounded-xl border border-cardborder space-y-2 relative group hover:border-indigo-500/40 transition';
                card.innerHTML = `
                    <div class="flex items-center justify-between">
                        <span class="text-[10px] font-mono uppercase px-2 py-0.5 rounded bg-indigo-500/10 text-indigo-400 border border-indigo-500/20 font-bold">
                            ${escapeHtml(r.relation_type)}
                        </span>
                        <button onclick="deleteRelation('${escapeHtml(r.id)}')" title="Elimina relazione" class="text-slate-500 hover:text-rose-400 p-0.5 transition">${svgIcon('x', 'w-3 h-3')}</button>
                    </div>
                    <div class="flex items-center justify-between text-xs py-1">
                        <div class="flex-1">
                            <div class="font-bold text-slate-100">${escapeHtml(r.from_name)}</div>
                            <span class="text-[9px] text-slate-500 font-mono">${escapeHtml(r.from_category)}</span>
                        </div>
                        <div class="px-2 text-indigo-400">${svgIcon('arrow-right', 'w-3.5 h-3.5')}</div>
                        <div class="flex-1 text-right">
                            <div class="font-bold text-slate-100">${escapeHtml(r.to_name)}</div>
                            <span class="text-[9px] text-slate-500 font-mono">${escapeHtml(r.to_category)}</span>
                        </div>
                    </div>
                `;
                c.appendChild(card);
            });
        }

        function openNewRelationModal() {
            document.getElementById('relation-modal').classList.remove('hidden');
        }

        async function handleCreateRelation(e) {
            e.preventDefault();
            const from_entity = document.getElementById('new-rel-from').value.trim();
            const relation_type = document.getElementById('new-rel-type').value.trim();
            const to_entity = document.getElementById('new-rel-to').value.trim();

            const res = await fetch('/api/relations', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ from_entity, relation_type, to_entity })
            });
            if (res.ok) {
                closeModal('relation-modal');
                document.getElementById('relation-form').reset();
                fetchStats();
                loadRelations();
            } else {
                const err = await res.json();
                alert(err.detail || 'Errore durante la creazione della relazione');
            }
        }

        async function deleteRelation(relId) {
            if (!confirm('Eliminare questa relazione dal Knowledge Graph?')) return;
            const res = await fetch(`/api/relations/${relId}`, { method: 'DELETE' });
            if (res.ok) {
                fetchStats();
                loadRelations();
            }
        }

        // --- Curation: Decisions & Timeline (Issue #29) ---

