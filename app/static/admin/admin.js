(() => {
  const API = '/api/v1';
  const ADMIN = `${API}/admin`;
  const state = {access: null, csrf: null, admin: null, section: 'overview', config: null, overview: null, tableRows: [], records: {}, exports: {}, offset: 0, hasNext: false, range: '30', customStart: '', customEnd: ''};
  let activeRecordKey = 'overview';
  const content = document.getElementById('page-content');
  const rolePermissions = {
    super_admin: ['*'],
    operations_admin: ['dashboard:read','analytics:read','users:read','users:manage','tailors:read','tailors:manage','marketplace:read','marketplace:manage','orders:read','orders:manage','support:read','support:manage','ai:read','referrals:read','subscriptions:read','audit:read','finance:read','finance:manage','settings:read','settings:manage'],
    finance_admin: ['dashboard:read','analytics:read','finance:read','finance:manage','audit:read'],
    marketplace_admin: ['dashboard:read','analytics:read','marketplace:read','marketplace:manage','orders:read','orders:manage','tailors:read','tailors:manage','audit:read'],
    customer_support_admin: ['dashboard:read','users:read','orders:read','support:read','support:manage','audit:read'],
    read_only_auditor: ['dashboard:read','analytics:read','users:read','tailors:read','marketplace:read','orders:read','support:read','ai:read','referrals:read','finance:read','audit:read','subscriptions:read','settings:read'],
  };
  const roleNames = {super_admin:'Super administrator',operations_admin:'Operations administrator',finance_admin:'Finance administrator',marketplace_admin:'Marketplace administrator',customer_support_admin:'Customer support administrator',read_only_auditor:'Read-only auditor'};
  const sections = {
    overview:{title:'Overview',subtitle:'A real-time view of the Naija AI Tailor platform.'},
    customers:{title:'Customer management',subtitle:'Search accounts and review account status and activity.'},
    tailors:{title:'Tailor applications',subtitle:'Review maker applications and portfolio moderation queues.'},
    sellers:{title:'Seller applications',subtitle:'Review marketplace seller applications and decisions.'},
    marketplace:{title:'Marketplace',subtitle:'Review catalog availability, categories and products.'},
    orders:{title:'Orders',subtitle:'Marketplace order queue and status history.'},
    tailoring:{title:'Tailoring requests',subtitle:'Review request assignment, quotation, payment and progress stages.'},
    growth:{title:'Subscriptions & referrals',subtitle:'Manage plan pricing and review subscription and referral activity.'},
    ai:{title:'AI Studio',subtitle:'Generation volume, success status and wallet charges. Customer images stay private.'},
    finance:{title:'Finance & settlements',subtitle:'Financial journal summaries, wallet activity, refunds and provider liabilities.'},
    support:{title:'Customer support',subtitle:'Triage support messages and status.'},
    settings:{title:'Platform settings',subtitle:'Review platform pricing, AI lifetime allowance and commission controls.'},
    audit:{title:'Audit trail',subtitle:'Review administrative actions recorded by the backend.'},
    admins:{title:'Administrator accounts',subtitle:'Assign least-privilege administrator roles and revoke existing sessions.'},
  };
  const requirements = {overview:'dashboard:read',customers:'users:read',tailors:'tailors:read',sellers:'marketplace:read',marketplace:'marketplace:read',orders:'orders:read',tailoring:'tailors:read',growth:'referrals:read',ai:'ai:read',finance:'finance:read',support:'support:read',settings:'settings:read',audit:'audit:read',admins:'*'};
  const can = (permission) => {
    const permissions = rolePermissions[state.admin?.role] || [];
    return permissions.includes('*') || permissions.includes(permission);
  };
  const esc = (value) => String(value ?? '—').replace(/[&<>"']/g, (ch) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));
  const fmt = (value) => value == null ? '—' : new Intl.NumberFormat('en-NG').format(Number(value));
  const naira = (kobo) => `₦${new Intl.NumberFormat('en-NG',{minimumFractionDigits:2,maximumFractionDigits:2}).format(Number(kobo || 0)/100)}`;
  const date = (value) => value ? new Intl.DateTimeFormat('en-NG',{dateStyle:'medium',timeStyle:'short'}).format(new Date(value)) : '—';
  const statusClass = (value) => ['approved','active','completed','delivered','resolved','succeeded','settled'].includes(String(value).toLowerCase()) ? 'green' : ['pending','requested','in_progress','processing','provider_pending'].includes(String(value).toLowerCase()) ? 'amber' : ['failed','rejected','cancelled','canceled','suspended','disputed'].includes(String(value).toLowerCase()) ? 'red' : 'blue';
  const errorText = (detail, fallback) => typeof detail==='string'?detail:Array.isArray(detail)?detail.map(item=>typeof item==='string'?item:(item?.msg||item?.message||'Invalid request')).join('; '):fallback;

  async function getCsrf() {
    const response = await fetch('/admin/session/csrf',{credentials:'same-origin',cache:'no-store'});
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || 'Secure session unavailable.');
    state.csrf = data.csrf_token;
  }
  async function refreshAccess() {
    if (!state.csrf) await getCsrf();
    const response = await fetch('/admin/session/refresh',{method:'POST',credentials:'same-origin',cache:'no-store',headers:{'X-CSRF-Token':state.csrf}});
    const data = await response.json().catch(()=>({}));
    if (!response.ok) throw new Error(data.detail || 'Your administrator session has expired.');
    state.access = data.access_token;
    state.csrf = data.csrf_token;
    state.admin = data.admin;
    updateAdminHeader();
  }
  async function api(path, options={}, mayRefresh=true) {
    if (!state.access) await refreshAccess();
    const headers = new Headers(options.headers || {});
    headers.set('Authorization',`Bearer ${state.access}`);
    if (options.body && !(options.body instanceof FormData) && !headers.has('Content-Type')) headers.set('Content-Type','application/json');
    const url = path.startsWith('http') || path===API || path.startsWith(`${API}/`) ? path : `${API}${path}`;
    let response = await fetch(url,{...options,headers,credentials:'same-origin',cache:'no-store'});
    if (response.status === 401 && mayRefresh) {
      state.access = null;
      await refreshAccess();
      headers.set('Authorization',`Bearer ${state.access}`);
      response = await fetch(url,{...options,headers,credentials:'same-origin',cache:'no-store'});
    }
    if (response.status === 204) return null;
    const data = await response.json().catch(()=>null);
    if (!response.ok) throw new Error(errorText(data?.detail,`Request failed (${response.status}).`));
    return data;
  }
  function toast(message, error=false) {
    const region = document.getElementById('toast-region');
    const item = document.createElement('div'); item.className=`toast${error?' error':''}`; item.textContent=message; region.replaceChildren(item);
    setTimeout(()=>item.remove(),4200);
  }
  function updateAdminHeader() {
    const label = state.admin?.phone_number || 'Administrator';
    document.getElementById('user-label').textContent = label;
    document.getElementById('user-role').textContent = roleNames[state.admin?.role] || 'Administrator';
    document.getElementById('user-avatar').textContent = (label.replace(/\D/g,'').slice(-2) || 'AD').slice(-1);
    document.getElementById('admins-nav').classList.toggle('hidden',state.admin?.role !== 'super_admin');
    document.querySelectorAll('.nav-item[data-section]').forEach((button)=>{
      const key=button.dataset.section;
      if(key==='admins') return;
      button.classList.toggle('hidden',!can(requirements[key]));
    });
  }
  function pageStart(section, actions='') {
    state.section=section; state.tableRows=[]; state.records={}; state.exports={}; const meta=sections[section] || sections.overview;
    document.getElementById('breadcrumb-title').textContent=meta.title;
    document.querySelectorAll('.nav-item[data-section]').forEach(b=>b.classList.toggle('active',b.dataset.section===section));
    document.getElementById('global-search').value=''; state.tableRows=[];
    content.innerHTML=`<div class="page-heading"><div><h1>${esc(meta.title)}</h1><p>${esc(meta.subtitle)}</p></div><div class="heading-actions">${actions}<button class="button button-primary" data-page-refresh>Refresh data&nbsp; ↻</button></div></div><div class="loading"></div>`;
  }
  function statCard(label,value,icon,foot='Verified database records') {
    return `<article class="stat-card"><span class="stat-icon">${esc(icon)}</span><div class="stat-label">${esc(label)}</div><div class="stat-value">${esc(value)}</div><div class="stat-foot">${esc(foot)}</div></article>`;
  }
  function chart(title,subtitle,series,key='count',color='#17a46c') {
    const values=series.map(p=>Number(p[key]||0)); const max=Math.max(...values,1); const width=760, height=190, left=26, top=12, bottom=25, plotH=height-top-bottom; const step=(width-left-8)/Math.max(values.length,1); const bar=Math.max(2,Math.min(16,step*.58));
    const bars=values.map((v,i)=>{const bh=Math.max(v?2:0,(v/max)*plotH); const x=left+i*step+(step-bar)/2; const y=top+plotH-bh; return `<rect class="chart-bar" x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${bar.toFixed(1)}" height="${bh.toFixed(1)}" rx="3" fill="${color}"><title>${esc(series[i]?.date||series[i]?.period)} · ${esc(fmt(v))}</title></rect>`;}).join('');
    const lines=[0,.33,.66,1].map(t=>{const y=top+plotH-t*plotH;return `<line class="chart-grid-line" x1="${left}" x2="${width-6}" y1="${y}" y2="${y}"/><text class="chart-label" x="0" y="${y+3}">${esc(fmt(Math.round(max*t)))}</text>`;}).join('');
    const labels=[0,Math.floor((values.length-1)/2),values.length-1].filter((n,i,a)=>values.length&&a.indexOf(n)===i).map(i=>`<text class="chart-label" text-anchor="${i===0?'start':i===values.length-1?'end':'middle'}" x="${left+i*step}" y="${height-5}">${esc((series[i]?.date||series[i]?.period||'').slice(5))}</text>`).join('');
    return `<section class="panel"><div class="panel-head"><div><h2>${esc(title)}</h2><p>${esc(subtitle)}</p></div><span class="badge green">${esc(fmt(values.reduce((a,b)=>a+b,0)))}</span></div><div class="chart-wrap"><svg viewBox="0 0 ${width} ${height}" role="img" aria-label="${esc(title)} trend">${lines}${bars}${labels}</svg></div></section>`;
  }
  function table(title, rows, columns, actions=()=>'', options={}) {
    const list=Array.isArray(rows)?rows:[]; const recordKey=options.recordKey||state.section; state.records[recordKey]=list; state.exports[recordKey]={rows:list,columns}; state.tableRows.push(...list);
    const head=columns.map(c=>`<th>${esc(c.label)}</th>`).join('')+(options.actions?'<th>Actions</th>':'');
    const body=list.map(row=>{activeRecordKey=recordKey;const rowActions=options.actions?actions(row):'';return `<tr data-search-row>${columns.map(c=>{
      let value=row[c.key];
      if(c.format==='date') value=date(value);
      else if(c.format==='money') value=naira(value);
      else if(c.format==='naira') value=`₦${new Intl.NumberFormat('en-NG',{minimumFractionDigits:2,maximumFractionDigits:2}).format(Number(value||0))}`;
      else if(c.format==='bool') value=`<span class="badge ${value?'green':'red'}">${value?'Yes':'No'}</span>`;
      else if(c.format==='status') value=`<span class="badge ${statusClass(value)}">${esc(value||'unknown')}</span>`;
      else value=esc(Array.isArray(value)?value.join(', '):value);
      return `<td>${value}</td>`;
    }).join('')}${options.actions?`<td>${rowActions}</td>`:''}</tr>`;}).join('');
    return `<section class="panel"><div class="panel-head"><div><h2>${esc(title)}</h2><p>${fmt(list.length)} shown · latest first</p></div>${list.length?`<button class="row-action" data-export="${esc(recordKey)}">Export CSV</button>`:''}</div>${list.length?`<div class="table-wrap"><table class="data-table"><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>`:'<div class="empty-state">No records match this view.</div>'}</section>`;
  }
  function action(label,id,kind='plain',extra='') {return `<button class="row-action ${kind.includes('reject')||kind==='danger'?'danger':''}" data-action="${esc(kind)}" data-record-key="${esc(activeRecordKey)}" data-id="${esc(id)}" ${extra}>${esc(label)}</button>`;}
  function overviewActions(){return `<label class="muted" for="range-select">Range</label><select class="select" id="range-select"><option value="today">Today</option><option value="yesterday">Yesterday</option><option value="7">Last 7 days</option><option value="30">Last 30 days</option><option value="this_month">This month</option><option value="last_month">Last month</option><option value="this_year">This year</option><option value="custom">Custom</option></select><span id="custom-range" class="custom-range hidden"><input class="select" type="date" id="range-start" value="${esc(state.customStart)}" aria-label="Start date"><input class="select" type="date" id="range-end" value="${esc(state.customEnd)}" aria-label="End date"><button class="button" id="range-apply">Apply</button></span>`;}
  function presetRange(preset){
    const today=new Date();const endToday=today.toISOString().slice(0,10);let start=new Date(today);let end=new Date(today);
    if(preset==='today'){}else if(preset==='yesterday'){start.setUTCDate(start.getUTCDate()-1);end=new Date(start);}
    else if(preset==='this_month')start=new Date(Date.UTC(today.getUTCFullYear(),today.getUTCMonth(),1));
    else if(preset==='last_month'){start=new Date(Date.UTC(today.getUTCFullYear(),today.getUTCMonth()-1,1));end=new Date(Date.UTC(today.getUTCFullYear(),today.getUTCMonth(),0));}
    else if(preset==='this_year')start=new Date(Date.UTC(today.getUTCFullYear(),0,1));
    else if(preset==='custom')return {start:state.customStart,end:state.customEnd};
    else start.setUTCDate(start.getUTCDate()-(Number(preset||30)-1));
    return {start:start.toISOString().slice(0,10),end:end.toISOString().slice(0,10)||endToday};
  }

  async function loadOverview(){
    pageStart('overview',overviewActions());
    try{
      const dash=await api(`${ADMIN}/dashboard`); state.overview=dash;
      const tasks=[]; const range=presetRange(state.range);
      if(can('analytics:read'))tasks.push(api(`${ADMIN}/analytics?start_date=${range.start}&end_date=${range.end}`).then(v=>['analytics',v]));
      if(can('finance:read')){tasks.push(api(`${ADMIN}/commissions?limit=1`).then(v=>['finance',v]));tasks.push(api(`${ADMIN}/financial-reconciliation`).then(v=>['reconciliation',v]));}
      if(can('settings:read'))tasks.push(api(`${ADMIN}/platform-config`).then(v=>['settings',v]));
      const loaded=Object.fromEntries(await Promise.all(tasks));const analytics=loaded.analytics;const finance=loaded.finance||{};const reconciliation=loaded.reconciliation||{};state.config=loaded.settings||null;
      const cards=[
        ['Customers',dash.total_customers,'♙',`${fmt(dash.active_customers)} active · ${fmt(dash.verified_customers)} verified`],
        ['New this month',dash.registrations_this_month,'↗',`${fmt(dash.registrations_today)} registered today`],
        ['Tailors',dash.total_tailors,'✂',`${fmt(dash.pending_tailors)} applications pending`],
        ['Sellers',dash.approved_sellers,'▣',`${fmt(dash.pending_seller_applications)} applications pending`],
        ['Marketplace orders',dash.total_orders,'▤',`${fmt(dash.pending_orders)} awaiting action`],
        ['Customer wallet liabilities',can('finance:read')?naira(dash.customer_wallet_liabilities_kobo):'Restricted','₦','Customer funds · not platform revenue'],
        ['AI designs',dash.ai_generated_images,'✧',`${fmt(dash.ai_generation_successful_batches)} successful batches`],
        ['Journal issues',can('finance:read')?fmt((reconciliation.issue_codes||[]).length+(reconciliation.wallet_discrepancies||[]).length):'Restricted','◈','Reconciliation findings'],
      ];
      const cardsHtml=cards.map(c=>statCard(...c)).join('');
      const financialDaily=can('finance:read')?(analytics.financial?.daily||[]):[];
      const chartMarkup=analytics?`<div class="dashboard-grid"><div>${chart('Customer registrations','Daily new accounts · UTC calendar dates',analytics.series.registrations)}${chart('Marketplace orders','New marketplace orders by day',analytics.series.marketplace_orders,'count','#4788d8')}${can('finance:read')?chart('Wallet deposits','Verified ledger credits · daily, ₦',financialDaily.map(x=>({date:x.date,amount:x.wallet_deposits_kobo/100})),'amount','#4788d8'):''}</div><div>${chart('AI design activity','Generation requests recorded per day',analytics.series.ai_requests,'count','#a17bd8')}${can('finance:read')?chart('Platform commission','Net journal commission movement · daily, ₦',financialDaily.map(x=>({date:x.date,amount:x.platform_commission_kobo/100})),'amount'):''}${can('finance:read')?chart('Marketplace gross','Verified marketplace funding journal credits · daily, ₦',financialDaily.map(x=>({date:x.date,amount:x.marketplace_gross_kobo/100})),'amount','#d49b2c'):''}</div></div><div class="dashboard-grid">${table('Top sellers · completed paid orders',analytics.top_sellers,[{key:'business_name',label:'Seller'},{key:'completed_orders',label:'Orders'},{key:'completed_gross_naira',label:'Gross (NGN)',format:'naira'}])}${table('Top tailors · completed paid requests',analytics.top_tailors,[{key:'business_name',label:'Tailor'},{key:'completed_orders',label:'Orders'},{key:'completed_gross_kobo',label:'Gross',format:'money'}])}${table('Popular products',analytics.popular_products,[{key:'name',label:'Product'},{key:'units_sold',label:'Units'},{key:'gross_naira',label:'Gross (NGN)',format:'naira'}])}${table('Popular categories',analytics.popular_categories,[{key:'name',label:'Category'},{key:'units_sold',label:'Units'},{key:'gross_naira',label:'Gross (NGN)',format:'naira'}])}</div>`:'<section class="panel"><div class="empty-state">Trend charts are not included in this role’s permissions.</div></section>';
      const breakdown=analytics?.commission_breakdown_kobo||{};
      const financeMarkup=can('finance:read')?`<section class="panel"><div class="panel-head"><div><h2>Financial position</h2><p>Journal-based liabilities and commission accruals</p></div></div><div class="detail-grid"><div class="detail-item"><small>Customer wallet liabilities</small><strong>${esc(naira(dash.customer_wallet_liabilities_kobo))}</strong></div><div class="detail-item"><small>Accrued commission</small><strong>${esc(naira(finance.earned_commission_kobo))}</strong></div><div class="detail-item"><small>Seller commission movement</small><strong>${esc(naira(breakdown.seller))}</strong></div><div class="detail-item"><small>Tailor commission movement</small><strong>${esc(naira(breakdown.tailor))}</strong></div><div class="detail-item"><small>Refund adjustments</small><strong>${esc(naira(breakdown.refund_adjustments))}</strong></div><div class="detail-item"><small>Provider pending earnings</small><strong>${esc(naira(finance.pending_provider_liabilities_kobo))}</strong></div><div class="detail-item"><small>Available provider earnings</small><strong>${esc(naira(finance.available_provider_liabilities_kobo))}</strong></div></div><div class="alert" style="margin-top:14px">Commission accruals are not verified bank receipts. Live settlements and Paystack transfers remain disabled.</div></section>`:'';
      content.innerHTML=`<div class="page-heading"><div><h1>Good to see you, administrator</h1><p>Here’s what’s happening across your platform today.</p></div><div class="heading-actions">${analytics?overviewActions():''}<button class="button button-primary" data-page-refresh>Refresh data&nbsp; ↻</button></div></div><section class="stats-grid">${cardsHtml}</section>${chartMarkup}${financeMarkup}<section class="panel"><div class="panel-head"><div><h2>Recent platform activity</h2><p>Latest support messages and order status updates</p></div>${can('support:read')?'<button class="row-action" data-go="support">Open support</button>':''}</div>${recentTable(dash.recent_activity||[])}</section>`;
      const rangeSelect=document.getElementById('range-select');if(rangeSelect){rangeSelect.value=state.range;const custom=document.getElementById('custom-range');custom.classList.toggle('hidden',state.range!=='custom');rangeSelect.addEventListener('change',async(e)=>{state.range=e.target.value;custom.classList.toggle('hidden',state.range!=='custom');if(state.range!=='custom')await refreshOverviewCharts(state.range);});document.getElementById('range-apply').addEventListener('click',async()=>{state.customStart=document.getElementById('range-start').value;state.customEnd=document.getElementById('range-end').value;const range=presetRange('custom');if(!range.start||!range.end||range.start>range.end){toast('Choose a valid start and end date.',true);return;}state.range='custom';await refreshOverviewCharts('custom');});}
    }catch(error){showError(error);}
  }
  function recentTable(rows){
    const list=rows.slice(0,10);return list.length?`<div class="table-wrap"><table class="data-table"><thead><tr><th>Activity</th><th>Reference</th><th>When</th></tr></thead><tbody>${list.map(r=>`<tr><td>${esc(r.title)}</td><td>${esc(r.order_id?`Order #${r.order_id}`:r.conversation_id?`Support #${r.conversation_id}`:'—')}</td><td>${esc(date(r.created_at))}</td></tr>`).join('')}</tbody></table></div>`:'<div class="empty-state">No recent activity yet.</div>';
  }
  async function refreshOverviewCharts(preset){
    try{const range=presetRange(preset);if(!range.start||!range.end||range.start>range.end)throw new Error('Choose a valid date range.');const d=await api(`${ADMIN}/analytics?start_date=${range.start}&end_date=${range.end}`);const financial=d.financial?.daily||[];const specs={'Customer registrations':chart('Customer registrations','Daily new accounts · UTC calendar dates',d.series.registrations),'Marketplace orders':chart('Marketplace orders','New marketplace orders by day',d.series.marketplace_orders,'count','#4788d8'),'AI design activity':chart('AI design activity','Generation requests recorded per day',d.series.ai_requests,'count','#a17bd8')};if(can('finance:read')){specs['Wallet deposits']=chart('Wallet deposits','Verified ledger credits · daily, ₦',financial.map(x=>({date:x.date,amount:x.wallet_deposits_kobo/100})),'amount','#4788d8');specs['Platform commission']=chart('Platform commission','Net journal commission movement · daily, ₦',financial.map(x=>({date:x.date,amount:x.platform_commission_kobo/100})),'amount');specs['Marketplace gross']=chart('Marketplace gross','Verified marketplace funding journal credits · daily, ₦',financial.map(x=>({date:x.date,amount:x.marketplace_gross_kobo/100})),'amount','#d49b2c');}content.querySelectorAll('.chart-wrap').forEach(wrap=>{const panel=wrap.closest('.panel');const title=panel?.querySelector('h2')?.textContent||'';if(!specs[title])return;const parsed=document.createElement('div');parsed.innerHTML=specs[title];panel.replaceWith(parsed.firstElementChild);});}catch(error){toast(error.message,true);}
  }
  async function loadTableSection(section, offset=0){
    state.offset=offset; state.hasNext=false;
    pageStart(section,`<select class="select" id="status-filter"><option value="">All statuses</option><option value="pending">Pending</option><option value="approved">Approved</option><option value="rejected">Rejected</option><option value="suspended">Suspended</option></select>`);
    try{
      let rows=[],cols=[],actions=()=>'',actionOpt=false;
      if(section==='customers'){
        const q=new URLSearchParams({offset:String(offset),limit:'50'}); rows=await api(`${ADMIN}/users?${q}`);
        cols=[{key:'id',label:'ID'},{key:'phone_number',label:'Phone'},{key:'email',label:'Email'},{key:'is_phone_verified',label:'Verified',format:'bool'},{key:'is_active',label:'Active',format:'bool'},{key:'created_at',label:'Registered',format:'date'}];
        actions=(r)=>`${action('Details',r.id,'customer-detail')} ${can('users:manage')?action(r.is_active?'Suspend':'Reactivate',r.id,'toggle'):''}`; actionOpt=true;
      }else if(section==='tailors'){
        const status=document.getElementById('status-filter').value; const url=`${API}/tailors/admin/applications?offset=${offset}&limit=50${status?`&status=${status}`:''}`; rows=await api(url);
        cols=[{key:'id',label:'Tailor ID'},{key:'business_name',label:'Business'},{key:'service_category',label:'Service'},{key:'state',label:'State'},{key:'approval_status',label:'Status',format:'status'},{key:'created_at',label:'Applied',format:'date'}];
        actions=(r)=>can('tailors:manage')&&r.approval_status==='pending'?`${action('Approve',r.id,'tailor-approve')} ${action('Reject',r.id,'tailor-reject')}`:''; actionOpt=true;
        const [portfolio,reviews]=await Promise.all([api(`${API}/tailors/admin/portfolio?offset=0&limit=50`),api(`${ADMIN}/tailor-reviews?offset=0&limit=50`)]);
        const appTable=table('Tailor applications',rows,cols,actions,{actions:true,recordKey:'tailor-applications'});
        const portfolioTable=table('Portfolio moderation',portfolio,[{key:'id',label:'Portfolio'},{key:'tailor_id',label:'Tailor'},{key:'title',label:'Title'},{key:'category',label:'Category'},{key:'status',label:'Status',format:'status'},{key:'created_at',label:'Submitted',format:'date'}],r=>`${action('Preview images',r.id,'portfolio-preview')} ${can('tailors:manage')&&r.status==='pending'?`${action('Approve',r.id,'portfolio-approve')} ${action('Reject',r.id,'portfolio-reject')}`:''}`,{actions:true,recordKey:'portfolio'});
        const reviewTable=table('Customer reviews',reviews,[{key:'id',label:'Review'},{key:'tailor_id',label:'Tailor'},{key:'customer_id',label:'Customer'},{key:'rating',label:'Rating'},{key:'body',label:'Review'},{key:'is_visible',label:'Published',format:'bool'}],r=>can('tailors:manage')?action(r.is_visible?'Hide':'Publish',r.id,'review-visibility'): '',{actions:true,recordKey:'reviews'});
        content.innerHTML=content.querySelector('.page-heading').outerHTML+appTable+portfolioTable+reviewTable;return;
      }else if(section==='sellers'){
        const status=document.getElementById('status-filter').value; rows=await api(`${ADMIN}/seller-applications?offset=${offset}&limit=50${status?`&status=${status}`:''}`);
        cols=[{key:'id',label:'Application'},{key:'business_name',label:'Business'},{key:'full_name',label:'Applicant'},{key:'state',label:'State'},{key:'category',label:'Category'},{key:'status',label:'Status',format:'status'},{key:'created_at',label:'Applied',format:'date'}];
        actions=(r)=>can('marketplace:manage')&&r.status==='pending'?`${action('Approve',r.id,'seller-approve')} ${action('Reject',r.id,'seller-reject')}`:''; actionOpt=true;
      }else if(section==='marketplace'){
        const [products,categories]=await Promise.all([api(`${ADMIN}/catalog/products?offset=0&limit=50`),api(`${ADMIN}/catalog/categories`)]);
        const tables=`${table('Product catalog',products,[{key:'id',label:'ID'},{key:'name',label:'Product'},{key:'category',label:'Category'},{key:'seller_id',label:'Seller'},{key:'price',label:'Price (NGN)'},{key:'stock_quantity',label:'Stock'},{key:'is_active',label:'Visible',format:'bool'}],r=>can('marketplace:manage')?action(r.is_active?'Hide listing':'Restore listing',r.id,'product-toggle'): '',{actions:can('marketplace:manage'),recordKey:'marketplace-products'})}${table('Categories',categories,[{key:'id',label:'ID'},{key:'name',label:'Category'},{key:'slug',label:'Slug'},{key:'is_active',label:'Active',format:'bool'}],r=>can('marketplace:manage')?`${action('Edit',r.id,'category-edit')} ${r.is_active?action('Archive',r.id,'category-archive'):''}`:'',{actions:can('marketplace:manage'),recordKey:'categories'})}`;
        content.innerHTML=content.querySelector('.page-heading').outerHTML+`${can('marketplace:manage')?'<div class="toolbar"><span class="muted">Category changes use the audited catalog endpoints.</span><button class="button button-primary" data-action="category-create">Add category</button></div>':''}`+tables; return;
      }else if(section==='orders'){
        rows=await api(`${API}/orders?offset=${offset}&limit=50`);
        cols=[{key:'order_number',label:'Order'},{key:'customer_id',label:'Customer'},{key:'seller_id',label:'Seller'},{key:'status',label:'Status',format:'status'},{key:'payment_status',label:'Payment',format:'status'},{key:'total',label:'Total (NGN)',format:'naira'},{key:'created_at',label:'Created',format:'date'}];
        actions=(r)=>`${action('Details & timeline',r.id,'order-detail')}${can('orders:manage')&&nextOrderStatus(r.status)?` ${action(`Set ${nextOrderStatus(r.status)}`,r.id,'order-status')}`:''}`; actionOpt=true;
      }else if(section==='tailoring'){
        rows=await api(`${API}/tailoring-requests?offset=${offset}&limit=50`);
        cols=[{key:'request_number',label:'Request'},{key:'customer_id',label:'Customer'},{key:'tailor_id',label:'Tailor'},{key:'garment_type',label:'Garment'},{key:'status',label:'Status',format:'status'},{key:'payment_status',label:'Payment',format:'status'},{key:'progress_stage',label:'Progress'},{key:'created_at',label:'Created',format:'date'}];
        actions=(r)=>`${action('Details & timeline',r.id,'tailoring-detail')}${can('tailors:manage')&&nextTailoringStatus(r.status)?` ${action(`Set ${nextTailoringStatus(r.status)}`,r.id,'tailoring-status')}`:''}`; actionOpt=true;
      }else if(section==='growth'){
        const [subs,refs,plans]=await Promise.all([api(`${ADMIN}/subscriptions?offset=0&limit=50`),api(`${ADMIN}/referrals?offset=0&limit=50`),api(`${API}/subscriptions/plans/admin`)]);
        const planTable=table('Subscription plans',plans,[{key:'id',label:'ID'},{key:'name',label:'Plan'},{key:'slug',label:'Slug'},{key:'price_kobo',label:'Price',format:'money'},{key:'billing_interval',label:'Interval'},{key:'duration_days',label:'Days'},{key:'is_active',label:'Active',format:'bool'}],r=>can('settings:manage')?action('Edit plan',r.id,'plan-edit'): '',{actions:true,recordKey:'plans'});
        content.innerHTML=content.querySelector('.page-heading').outerHTML+planTable+table('Subscriptions',subs,[{key:'id',label:'ID'},{key:'user_id',label:'Customer'},{key:'plan_id',label:'Plan'},{key:'status',label:'Status',format:'status'},{key:'amount_kobo',label:'Amount',format:'money'},{key:'starts_at',label:'Started',format:'date'},{key:'ends_at',label:'Ends',format:'date'}])+table('Referral activity',refs,[{key:'referrer_user_id',label:'Referrer'},{key:'referred_user_id',label:'Referred user'},{key:'eligibility_event',label:'Qualifying event'},{key:'status',label:'Status',format:'status'},{key:'created_at',label:'Created',format:'date'}]); return;
      }else if(section==='ai'){
        const [data,video,config]=await Promise.all([api(`${ADMIN}/ai-generations?offset=0&limit=50`),api(`${ADMIN}/video-generation-jobs?offset=0&limit=50`),api(`${ADMIN}/platform-config`)]);
        const freeQuota=config.ai_billing?.free_quota;
        const headline=`<section class="stats-grid">${statCard('Successful images',fmt(data.total_images),'✧','Saved design records')}${statCard('AI generation charges',naira(data.total_charged_kobo),'₦','Wallet charges recorded')}${statCard('Lifetime free quota',fmt(freeQuota),'◌','Current platform setting')}${statCard('Video jobs',fmt(video.length),'▣','Video generation remains disabled')}</section><div class="alert">Customer image content is intentionally not loaded in this admin view. Provider costs are not reported because a reliable cost ledger is unavailable.</div>`;
        content.innerHTML=content.querySelector('.page-heading').outerHTML+headline+table('Generation request history',data.batches,[{key:'id',label:'Batch'},{key:'user_id',label:'Customer'},{key:'status',label:'Status',format:'status'},{key:'generated_count',label:'Images'},{key:'charged_kobo',label:'Charged',format:'money'},{key:'created_at',label:'When',format:'date'}])+table('Video job records',video,[{key:'id',label:'Job'},{key:'user_id',label:'Customer'},{key:'design_id',label:'Design reference'},{key:'status',label:'Status',format:'status'},{key:'failure_code',label:'Failure code'},{key:'created_at',label:'Created',format:'date'}]); return;
      }else if(section==='finance'){
        const range=state.reportRange||presetRange('30');const [comm,rec,tx,settlements,refunds,receivables,report]=await Promise.all([api(`${ADMIN}/commissions?offset=0&limit=50`),api(`${ADMIN}/financial-reconciliation`),api(`${ADMIN}/wallet-transactions?offset=0&limit=50`),api(`${ADMIN}/commission-settlements?offset=0&limit=50`),api(`${ADMIN}/refunds?offset=0&limit=50`),api(`${ADMIN}/provider-receivables?offset=0&limit=50`),api(`${ADMIN}/financial-reports?start_date=${range.start}&end_date=${range.end}`)]);
        const cards=`<section class="stats-grid">${statCard('Accrued commissions',naira(comm.earned_kobo),'₦','Ledger recognition')}${statCard('Pending provider earnings',naira(comm.pending_provider_liabilities_kobo),'◷','Provider liability')}${statCard('Available provider earnings',naira(comm.available_provider_liabilities_kobo),'↗','Provider liability')}${statCard('Outstanding receivables',naira(comm.outstanding_provider_receivables_kobo),'!','Needs review')}${statCard('Wallet transactions',fmt(tx.length),'⇄','Latest 50 records')}${statCard('Reconciliation findings',fmt(comm.reconciliation_issue_count),'◈','Unresolved findings')}</section><div class="alert">Live transfers are disabled. No bank transfers are sent from this dashboard. Wallet balances cannot be edited here.</div>`;
        const reportToolbar=`<div class="toolbar"><label>From <input class="select" type="date" id="report-start" value="${range.start}"></label><label>To <input class="select" type="date" id="report-end" value="${range.end}"></label><button class="button" id="report-apply">Apply dates</button><label>Period <select class="select" id="report-period"><option value="daily">Daily</option><option value="weekly">Weekly</option><option value="monthly">Monthly</option></select></label><label>Chart <select class="select" id="report-metric"><option value="platform_commission_kobo">Platform commission</option><option value="marketplace_gross_kobo">Marketplace gross</option><option value="tailoring_gross_kobo">Tailoring gross</option><option value="wallet_deposits_kobo">Wallet deposits</option><option value="processing_fees_kobo">Processing fees</option></select></label><button class="button" id="report-export">Export report CSV</button></div>`;
        const reportRows=report.series.daily;state.exports['financial-report']={rows:reportRows,columns:[{key:'date',label:'Date'},...Object.keys(reportRows[0]||{}).filter(k=>k!=='date').map(k=>({key:k,label:k.replaceAll('_',' ')}))]};
        content.innerHTML=content.querySelector('.page-heading').outerHTML+cards+reportToolbar+`<section class="panel" id="financial-report-panel"><div class="panel-head"><div><h2>Verified journal activity</h2><p>${report.start_date} to ${report.end_date} · amounts in kobo</p></div></div>${table('Daily financial report',reportRows,[{key:'date',label:'Date'},...Object.keys(reportRows[0]||{}).filter(k=>k!=='date').map(k=>({key:k,label:k.replaceAll('_',' '),format:'money'}))],()=>'',{recordKey:'financial-report'})}</section>`+table('Wallet transaction activity',tx,[{key:'id',label:'Transaction'},{key:'user_id',label:'Customer'},{key:'reference',label:'Reference'},{key:'transaction_type',label:'Type'},{key:'status',label:'Status',format:'status'},{key:'amount_kobo',label:'Amount',format:'money'},{key:'created_at',label:'Created',format:'date'}],()=>'',{recordKey:'wallet-transactions'})+table('Commission snapshots',comm.records,[{key:'provider_type',label:'Provider'},{key:'provider_user_id',label:'Provider ID'},{key:'source_type',label:'Source'},{key:'gross_kobo',label:'Gross',format:'money'},{key:'rate_bps',label:'Rate bps'},{key:'commission_kobo',label:'Commission',format:'money'},{key:'status',label:'Status',format:'status'}],()=>'',{recordKey:'commission-records'})+`<div class="alert">Settlement records below are for reconciliation only. Approval and live transfers are intentionally unavailable in this portal.</div>`+table('Settlement reconciliation',settlements,[{key:'id',label:'ID'},{key:'provider_type',label:'Provider'},{key:'provider_user_id',label:'Provider'},{key:'amount_kobo',label:'Amount',format:'money'},{key:'status',label:'Status',format:'status'},{key:'reference',label:'Reference'},{key:'created_at',label:'Created',format:'date'}],()=>'',{recordKey:'settlements'})+table('Refund requests',refunds,[{key:'id',label:'ID'},{key:'reference',label:'Reference'},{key:'source_type',label:'Source'},{key:'amount_kobo',label:'Amount',format:'money'},{key:'status',label:'Status',format:'status'},{key:'created_at',label:'Created',format:'date'}],r=>can('finance:manage')&&['requested','approved'].includes(r.status)?`${action('Approve',r.id,'refund-approve')} ${action('Reject',r.id,'refund-reject')}`:'',{actions:can('finance:manage'),recordKey:'refunds'})+table('Provider receivables',receivables,[{key:'id',label:'ID'},{key:'provider_user_id',label:'Provider'},{key:'source_type',label:'Source'},{key:'original_amount_kobo',label:'Original',format:'money'},{key:'outstanding_amount_kobo',label:'Outstanding',format:'money'},{key:'status',label:'Status',format:'status'}],()=>'',{recordKey:'receivables'});
        const reportChart=document.createElement('div');reportChart.id='report-chart';reportChart.innerHTML=chart('Platform commission · daily','Net commission journal movement · ₦',report.series.daily.map(x=>({date:x.date,amount:x.platform_commission_kobo/100})),'amount');document.getElementById('financial-report-panel').prepend(reportChart);
        const renderFinancialReport=()=>{const key=document.getElementById('report-period').value;const metric=document.getElementById('report-metric').value;const labels={platform_commission_kobo:'Platform commission',marketplace_gross_kobo:'Marketplace gross',tailoring_gross_kobo:'Tailoring gross',wallet_deposits_kobo:'Wallet deposits',processing_fees_kobo:'Processing fees'};const data=report.series[key]||[];const dateKey=key==='daily'?'date':'period';const cols=[{key:dateKey,label:key==='daily'?'Date':'Period'},...Object.keys(data[0]||{}).filter(k=>k!==dateKey).map(k=>({key:k,label:k.replaceAll('_',' '),format:'money'}))];reportChart.innerHTML=chart(`${labels[metric]} · ${key}`,`Journal activity · ${report.start_date} to ${report.end_date} · ₦`,data.map(x=>({period:x.period||x.date,amount:Number(x[metric]||0)/100})),'amount');const old=document.getElementById('financial-report-table');if(old)old.remove();const tableHolder=document.createElement('div');tableHolder.id='financial-report-table';tableHolder.innerHTML=table(`${key[0].toUpperCase()+key.slice(1)} report`,data,cols,()=>'',{recordKey:'financial-report'});document.getElementById('financial-report-panel').append(tableHolder);state.exports['financial-report']={rows:data,columns:cols};};document.getElementById('report-period').addEventListener('change',renderFinancialReport);document.getElementById('report-metric').addEventListener('change',renderFinancialReport);
        document.getElementById('report-apply').addEventListener('click',async()=>{const start=document.getElementById('report-start').value,end=document.getElementById('report-end').value;if(!start||!end||start>end){toast('Choose a valid date range.',true);return;}try{state.reportRange={start,end};await loadTableSection('finance',0);}catch(error){toast(error.message,true);}});
        document.getElementById('report-export').addEventListener('click',()=>exportCsv('financial-report')); return;
      }else if(section==='support'){
        rows=await api(`${API}/support/messages?offset=${offset}&limit=50`);
        cols=[{key:'id',label:'ID'},{key:'name',label:'Customer'},{key:'email',label:'Email'},{key:'subject',label:'Subject'},{key:'status',label:'Status',format:'status'},{key:'created_at',label:'Received',format:'date'}];
        actions=(r)=>`${action('Read',r.id,'support-detail')} ${can('support:manage')&&['open','in_progress'].includes(r.status)?action('Resolve',r.id,'support-resolve'):''}`;actionOpt=true;
      }else if(section==='audit'){
        rows=await api(`${ADMIN}/audit-logs?offset=${offset}&limit=50`);
        cols=[{key:'created_at',label:'When',format:'date'},{key:'admin_id',label:'Admin'},{key:'action',label:'Action'},{key:'target_type',label:'Target'},{key:'target_id',label:'Target ID'},{key:'details',label:'Details'}];
      }else if(section==='admins'){
        if(state.admin?.role!=='super_admin') throw new Error('Only a super administrator can manage admin accounts.');
        rows=await api(`${ADMIN}/admins`);
        cols=[{key:'id',label:'ID'},{key:'phone_number',label:'Phone'},{key:'email',label:'Email'},{key:'role',label:'Role'},{key:'is_active',label:'Active',format:'bool'}];
        actions=(r)=>r.id===state.admin.id?'<span class="muted">Current session</span>':`<select class="select" data-role-id="${esc(r.id)}"><option value="${esc(r.role)}">${esc(roleNames[r.role])}</option>${Object.entries(roleNames).filter(([k])=>k!==r.role).map(([k,v])=>`<option value="${esc(k)}">${esc(v)}</option>`).join('')}</select> <button class="row-action" data-action="admin-role" data-record-key="admins" data-id="${esc(r.id)}">Update role</button>`; actionOpt=true;
      }
      state.hasNext=rows.length===50;
      const pager=`<div class="toolbar pagination"><span class="muted">Showing ${rows.length?offset+1:'0'}–${offset+rows.length}${rows.length===50?'+':''}</span><div><button class="button" data-page-prev ${offset===0?'disabled':''}>Previous</button> <button class="button" data-page-next ${state.hasNext?'':'disabled'}>Next</button></div></div>`;
      content.innerHTML=content.querySelector('.page-heading').outerHTML+table(sections[section].title,rows,cols,actions,{actions:actionOpt})+pager;
      const filter=document.getElementById('status-filter'); if(filter)filter.addEventListener('change',()=>loadTableSection(section,0));
    }catch(error){showError(error);}
  }
  // Completion is confirmed by the customer, which is the point that releases
  // provider earnings. An admin dashboard must never advance through that gate.
  function nextOrderStatus(status){return ({pending:'accepted',accepted:'processing',processing:'ready',ready:'shipped',shipped:'delivered'})[status]||'';}
  function nextTailoringStatus(status){return ({pending:'accepted',accepted:'processing',processing:'ready'})[status]||'';}
  async function loadSettings(){
    pageStart('settings');
    try{const [config, videoStatus]=await Promise.all([api(`${ADMIN}/platform-config`),api(`${API}/ai-designs/video/status`)]);state.config=config;
      const referral=JSON.stringify(config.referral_program,null,2);
      content.innerHTML=`<div class="page-heading"><div><h1>${esc(sections.settings.title)}</h1><p>${esc(sections.settings.subtitle)}</p></div>${can('settings:manage')?'<button class="button button-primary" id="settings-save">Save AI settings</button>':''}</div><section class="panel"><div class="panel-head"><div><h2>AI Studio billing</h2><p>The free quota remains lifetime-based and existing settings are preserved.</p></div><span class="badge ${videoStatus.enabled?'red':'green'}">Video ${videoStatus.enabled?'enabled':'disabled'}</span></div><div class="settings-grid"><div class="settings-field"><label for="free-quota">Lifetime free image quota</label><input id="free-quota" type="number" min="0" max="100000" value="${esc(config.ai_billing.free_quota)}" ${can('settings:manage')?'':'disabled'}></div><div class="settings-field"><label for="image-price">Price per image (kobo)</label><input id="image-price" type="number" min="0" max="100000000" value="${esc(config.ai_billing.price_kobo)}" ${can('settings:manage')?'':'disabled'}></div><div class="settings-field"><label>Seller commission</label><input value="${esc(config.commission_program.seller_rate_bps/100)}% · deducted from provider earnings" disabled></div><div class="settings-field"><label>Tailor commission</label><input value="${esc(config.commission_program.tailor_rate_bps/100)}% · deducted from provider earnings" disabled></div></div><div class="alert" style="margin-top:18px">Provider credentials and secrets are never shown. The commission collection switch remains disabled by the backend.</div></section><section class="panel"><div class="panel-head"><div><h2>Referral reward configuration</h2><p>Read-only here to prevent malformed or duplicate milestone awards.</p></div></div><pre class="data-table" style="white-space:pre-wrap;overflow:auto">${esc(referral)}</pre></section>`;
      const saveButton=document.getElementById('settings-save');if(saveButton)saveButton.addEventListener('click',async()=>{const updated=structuredClone(state.config);updated.ai_billing.free_quota=Number(document.getElementById('free-quota').value);updated.ai_billing.price_kobo=Number(document.getElementById('image-price').value);try{state.config=await api(`${ADMIN}/platform-config`,{method:'PUT',body:JSON.stringify(updated)});toast('AI billing settings saved.');await loadSettings();}catch(error){toast(error.message,true);}});
    }catch(error){showError(error);}
  }
  async function loadSection(section){
    if(!can(requirements[section])){toast('Your role cannot access that module.',true);return;}
    if(section==='overview')return loadOverview();
    if(section==='settings')return loadSettings();
    return loadTableSection(section);
  }
  function showError(error){content.innerHTML=`<div class="page-heading"><div><h1>${esc(sections[state.section]?.title||'Admin workspace')}</h1><p>We could not load this view.</p></div><button class="button button-primary" data-page-refresh>Try again</button></div><section class="panel"><div class="alert">${esc(error.message||'Unexpected service error.')}</div></section>`;}
  function showModal(title, body){const root=document.getElementById('modal-root');root.innerHTML=`<div class="modal-backdrop" data-close-modal><section class="modal" role="dialog" aria-modal="true" aria-label="${esc(title)}"><button class="row-action close" data-close-modal>Close</button><h2>${esc(title)}</h2>${body}</section></div>`;root.querySelector('.modal').addEventListener('click',e=>e.stopPropagation());root.querySelectorAll('[data-close-modal]').forEach(b=>b.addEventListener('click',()=>root.replaceChildren()));}
  function exportCsv(key){
    const data=state.exports[key];if(!data)return;
    const cell=(value)=>{let text=value==null?'':String(value);if(/^[\s]*[=+@\-\t\r]/.test(text))text="'"+text;text=text.replaceAll('"','""');return `"${text}"`;};
    const lines=[data.columns.map(c=>cell(c.label)).join(','),...data.rows.map(row=>data.columns.map(c=>cell(row[c.key])).join(','))];
    const blob=new Blob(['\uFEFF'+lines.join('\r\n')],{type:'text/csv;charset=utf-8'});const url=URL.createObjectURL(blob);const link=document.createElement('a');link.href=url;link.download=`naija-admin-${key}-${new Date().toISOString().slice(0,10)}.csv`;link.click();URL.revokeObjectURL(url);
  }
  async function runAction(actionName,id,button){
    const encoded=encodeURIComponent(id);
    const recordSet=state.records[button?.dataset?.recordKey]||state.tableRows;
    if(actionName==='category-create'){
      const name=prompt('Category name:');if(!name||name.trim().length<2)return;
      const description=prompt('Short category description (optional):')||'';
      const slug=name.trim().toLowerCase().replace(/[^a-z0-9]+/g,'-').replace(/^-|-$/g,'');
      await api(`${API}/categories`,{method:'POST',body:JSON.stringify({name:name.trim(),slug,description})});toast('Category created.');return loadSection('marketplace');
    }
    if(actionName==='category-edit'){
      const row=recordSet.find(x=>String(x.id)===String(id));if(!row)return;
      const name=prompt('Category name:',row.name);if(!name||name.trim().length<2)return;
      const description=prompt('Category description:',row.description||'')||'';const slug=name.trim().toLowerCase().replace(/[^a-z0-9]+/g,'-').replace(/^-|-$/g,'');
      await api(`${API}/categories/${encoded}`,{method:'PUT',body:JSON.stringify({name:name.trim(),slug,description})});toast('Category updated.');return loadSection('marketplace');
    }
    if(actionName==='category-archive'){
      const row=recordSet.find(x=>String(x.id)===String(id));if(!row||!confirm(`Archive category “${row.name}”? Existing order history stays intact.`))return;
      await api(`${API}/categories/${encoded}`,{method:'DELETE'});toast('Category archived.');return loadSection('marketplace');
    }
    if(actionName==='customer-detail'){
      const d=await api(`${ADMIN}/users/${encoded}/profile`);
      showModal(`Customer ${d.id}`,`<div class="detail-grid"><div class="detail-item"><small>Phone</small><strong>${esc(d.phone_number)}</strong></div><div class="detail-item"><small>Email</small><strong>${esc(d.email)}</strong></div><div class="detail-item"><small>Wallet balance</small><strong>${esc(d.wallet?naira(d.wallet.balance_kobo):'No wallet')}</strong></div><div class="detail-item"><small>Account status</small><strong>${esc(d.is_active?'Active':'Suspended')}</strong></div>${Object.entries(d.counts||{}).map(([k,v])=>`<div class="detail-item"><small>${esc(k.replaceAll('_',' '))}</small><strong>${esc(fmt(v))}</strong></div>`).join('')}</div>`);return;
    }
    if(actionName==='order-detail'){
      const order=await api(`${API}/orders/${encoded}`);const history=(order.events||[]).map(e=>`<li><strong>${esc(e.status)}</strong><span>${esc(date(e.created_at))} · ${esc(e.note||'Status recorded')}</span></li>`).join('')||'<li>No status events recorded.</li>';
      const lines=(order.items||[]).map(i=>`<li>${esc(i.product_name)} × ${esc(i.quantity)} — ${esc(naira(Math.round(Number(i.unit_price)*100)*Number(i.quantity)))}</li>`).join('')||'<li>No line items.</li>';
      showModal(`Order ${order.order_number}`,`<div class="detail-grid"><div class="detail-item"><small>Status</small><strong>${esc(order.status)}</strong></div><div class="detail-item"><small>Payment</small><strong>${esc(order.payment_status)} · ${esc(order.payment_method)}</strong></div><div class="detail-item"><small>Customer / seller</small><strong>${esc(order.customer_id)} / ${esc(order.seller_id)}</strong></div><div class="detail-item"><small>Total</small><strong>${esc(naira(Math.round(Number(order.total)*100)))}</strong></div><div class="detail-item"><small>Delivery</small><strong>${esc(order.delivery_address)}</strong></div><div class="detail-item"><small>Customer note</small><strong>${esc(order.customer_note||'—')}</strong></div></div><h3>Items</h3><ul>${lines}</ul><h3>Order activity</h3><ol class="activity-timeline">${history}</ol>`);return;
    }
    if(actionName==='tailoring-detail'){
      const [request,quotes]=await Promise.all([api(`${API}/tailoring-requests/${encoded}`),api(`${API}/tailoring-pricing/requests/${encoded}/quotations`)]);const history=(request.events||[]).map(e=>`<li><strong>${esc(e.status)}</strong><span>${esc(date(e.created_at))} · ${esc(e.note||'Status recorded')}</span></li>`).join('')||'<li>No progress events recorded.</li>';const quoteRows=(quotes||[]).map(q=>`<tr><td>${esc(q.version)}</td><td>${esc(naira(q.amount_kobo))}</td><td>${esc(q.status)}</td><td>${esc(q.note||'—')}</td><td>${esc(date(q.created_at))}</td></tr>`).join('')||'<tr><td colspan="5">No quotations recorded.</td></tr>';
      showModal(`Tailoring ${request.request_number}`,`<div class="detail-grid"><div class="detail-item"><small>Garment</small><strong>${esc(request.garment_type)}</strong></div><div class="detail-item"><small>Customer / tailor</small><strong>${esc(request.customer_id)} / ${esc(request.tailor_name||request.tailor_id)}</strong></div><div class="detail-item"><small>Status / progress</small><strong>${esc(request.status)} / ${esc(request.progress_stage||'—')}</strong></div><div class="detail-item"><small>Payment</small><strong>${esc(request.payment_status)} · ${esc(naira(request.payment_amount_kobo))}</strong></div><div class="detail-item"><small>Delivery estimate</small><strong>${esc(date(request.estimated_completion_at))}</strong></div><div class="detail-item"><small>Delivery address</small><strong>${esc(request.delivery_address)}</strong></div></div><h3>Quotation history</h3><div class="table-wrap"><table class="data-table"><thead><tr><th>Version</th><th>Amount</th><th>Status</th><th>Note</th><th>Created</th></tr></thead><tbody>${quoteRows}</tbody></table></div><h3>Progress and payment timeline</h3><ol class="activity-timeline">${history}</ol>`);return;
    }
    if(actionName==='portfolio-preview'){
      const row=(recordSet||[]).find(x=>String(x.id)===String(id));if(!row)return;const first=row.images?.[0];if(!first){toast('No portfolio image is attached.',true);return;}const response=await fetch(first.url,{headers:{Authorization:`Bearer ${state.access}`},cache:'no-store'});if(!response.ok)throw new Error(response.status===404?'Image is unavailable or not approved.':`Portfolio image request failed (${response.status}).`);const imageUrl=URL.createObjectURL(await response.blob());showModal(`Portfolio: ${row.title}`,`<p>${esc(row.category)} · ${esc(row.status)}</p><img src="${imageUrl}" alt="Portfolio preview" style="max-width:100%;max-height:65vh;object-fit:contain">`);return;
    }
    if(actionName==='portfolio-approve'||actionName==='portfolio-reject'){
      const status=actionName.endsWith('approve')?'approved':'rejected';const reason=prompt(`Reason to ${status} this portfolio entry:`);if(!reason||reason.trim().length<3)return;await api(`${API}/tailors/admin/portfolio/${encoded}/moderation?status=${status}`,{method:'PATCH',body:JSON.stringify({reason:reason.trim()})});toast(`Portfolio ${status}.`);return loadSection('tailors');
    }
    if(actionName==='review-visibility'){
      const row=recordSet.find(x=>String(x.id)===String(id));if(!row)return;const reason=prompt(`${row.is_visible?'Hide':'Publish'} reason:`);if(!reason||reason.trim().length<3)return;await api(`${ADMIN}/tailor-reviews/${encoded}/visibility`,{method:'PATCH',body:JSON.stringify({is_visible:!row.is_visible,reason:reason.trim()})});toast('Review visibility updated.');return loadSection('tailors');
    }
    if(actionName==='plan-edit'){
      const row=recordSet.find(x=>String(x.id)===String(id));if(!row)return;const name=prompt('Plan name:',row.name);if(!name)return;const slug=prompt('Plan slug:',row.slug);if(!slug)return;const price=prompt('Price in kobo:',String(row.price_kobo));if(price===null)return;const duration=prompt('Duration in days:',String(row.duration_days));if(duration===null)return;const featuresText=prompt('Features as comma-separated values:',(row.features||[]).join(', '));if(featuresText===null)return;const payload={name:name.trim(),slug:slug.trim(),description:row.description||null,price_kobo:Number(price),billing_interval:row.billing_interval,duration_days:Number(duration),features:featuresText.split(',').map(x=>x.trim()).filter(Boolean)};await api(`${API}/subscriptions/plans/${encoded}`,{method:'PUT',body:JSON.stringify(payload)});toast('Plan updated. Existing subscriptions retain their purchased amount and dates.');return loadSection('growth');
    }
    if(actionName==='support-detail'){
      const row=recordSet.find(x=>String(x.id)===String(id)); if(!row)return;
      showModal(`Support request #${id}`,`<div class="detail-grid"><div class="detail-item"><small>Customer</small><strong>${esc(row.name)} · ${esc(row.email)}</strong></div><div class="detail-item"><small>Status</small><strong>${esc(row.status)}</strong></div><div class="detail-item"><small>Subject</small><strong>${esc(row.subject)}</strong></div></div><p>${esc(row.message)}</p>`);return;
    }
    if(actionName==='admin-role'){
      const select=document.querySelector(`[data-role-id="${CSS.escape(String(id))}"]`);if(!select)return;
      if(!confirm(`Change administrator ${id} to ${roleNames[select.value]}? Their current sessions will be revoked.`))return;
      await api(`${ADMIN}/admins/${encoded}/role`,{method:'PATCH',body:JSON.stringify({role:select.value})});toast('Admin role updated; existing sessions were revoked.');return loadSection('admins');
    }
    if(actionName==='toggle'){
      const row=recordSet.find(x=>String(x.id)===String(id));if(!row)return;
      const is_active=!row.is_active; if(!confirm(`${is_active?'Reactivate':'Suspend'} this account? Existing sessions are revoked on suspension.`))return;
      await api(`${ADMIN}/users/${encoded}`,{method:'PATCH',body:JSON.stringify({is_active})});toast(`Account ${is_active?'reactivated':'suspended'}.`);return loadSection('customers');
    }
    if(actionName==='seller-approve'||actionName==='seller-reject'){
      const status=actionName.endsWith('approve')?'approved':'rejected'; const reason=prompt(`Reason for ${status} decision (required):`);if(!reason||reason.trim().length<3)return;
      await api(`${ADMIN}/seller-applications/${encoded}`,{method:'PATCH',body:JSON.stringify({status,reason})});toast(`Seller application ${status}.`);return loadSection('sellers');
    }
    if(actionName==='tailor-approve'||actionName==='tailor-reject'){
      const status=actionName.endsWith('approve')?'approved':'rejected'; const reason=prompt(`Reason for ${status} decision (required):`);if(!reason||reason.trim().length<3)return;
      await api(`${API}/tailors/admin/applications/${encoded}`,{method:'PATCH',body:JSON.stringify({status,reason})});toast(`Tailor application ${status}.`);return loadSection('tailors');
    }
    if(actionName==='product-toggle'){
      const row=recordSet.find(x=>String(x.id)===String(id));if(!row)return; const is_active=!row.is_active;const reason=prompt(`Reason to ${is_active?'restore':'hide'} this listing:`);if(!reason||reason.trim().length<3)return;
      await api(`${ADMIN}/catalog/products/${encoded}`,{method:'PATCH',body:JSON.stringify({is_active,reason})});toast(`Product visibility ${is_active?'restored':'removed'}.`);return loadSection('marketplace');
    }
    if(actionName==='order-status'){
      const row=recordSet.find(x=>String(x.id)===String(id));if(!row)return;const next=nextOrderStatus(row.status);if(!next)return;
      const explanation=next==='completed'?' This confirms customer completion and may release provider earnings.':'';
      if(!confirm(`Advance order ${row.order_number} from ${row.status} to ${next}?${explanation}`))return;
      await api(`${API}/orders/${encoded}/status`,{method:'PATCH',body:JSON.stringify({status:next,note:'Admin action in operations portal'})});toast(`Order moved to ${next}.`);return loadSection('orders');
    }
    if(actionName==='tailoring-status'){
      const row=recordSet.find(x=>String(x.id)===String(id));if(!row)return;const next=nextTailoringStatus(row.status);if(!next)return;
      const note=next==='completed'?' This confirms completion and may release provider earnings.':'';
      if(!confirm(`Advance tailoring request ${row.request_number} from ${row.status} to ${next}?${note}`))return;
      await api(`${API}/tailoring-requests/${encoded}/status`,{method:'PATCH',body:JSON.stringify({status:next,note:'Admin action in operations portal'})});toast(`Tailoring request moved to ${next}.`);return loadSection('tailoring');
    }
    if(actionName==='support-resolve'){
      const row=recordSet.find(x=>String(x.id)===String(id));if(!row)return;const next=row.status==='open'?'in_progress':'resolved';
      await api(`${API}/support/messages/${encoded}`,{method:'PATCH',body:JSON.stringify({status:next})});toast(`Support request marked ${next}.`);return loadSection('support');
    }
    if(actionName==='refund-approve'||actionName==='refund-reject'){
      if(!confirm(`${actionName==='refund-approve'?'Approve and process':'Reject'} refund ${id}? This financial decision is audited.`))return;
      if(actionName==='refund-approve')await api(`${ADMIN}/refunds/${encoded}/approve`,{method:'POST'});
      else {const reason=prompt('Reason for rejection:');if(!reason||reason.trim().length<3)return;await api(`${ADMIN}/refunds/${encoded}/reject`,{method:'POST',body:JSON.stringify({reason})});}
      toast('Refund action recorded.');return loadSection('finance');
    }
  }
  document.getElementById('primary-nav').addEventListener('click',e=>{const btn=e.target.closest('[data-section]');if(btn){document.getElementById('sidebar').classList.remove('open');state.offset=0;loadSection(btn.dataset.section);}});
  content.addEventListener('click',async e=>{const prev=e.target.closest('[data-page-prev]');if(prev&&!prev.disabled)return loadTableSection(state.section,Math.max(0,state.offset-50));const next=e.target.closest('[data-page-next]');if(next&&!next.disabled)return loadTableSection(state.section,state.offset+50);const exportButton=e.target.closest('[data-export]');if(exportButton)return exportCsv(exportButton.dataset.export);const refresh=e.target.closest('[data-page-refresh]');if(refresh)return loadSection(state.section);const go=e.target.closest('[data-go]');if(go)return loadSection(go.dataset.go);const actionButton=e.target.closest('[data-action]');if(actionButton){try{await runAction(actionButton.dataset.action,actionButton.dataset.id,actionButton);}catch(error){toast(error.message,true);}}});
  document.getElementById('global-search').addEventListener('input',e=>{const term=e.target.value.toLowerCase();content.querySelectorAll('[data-search-row]').forEach(row=>row.hidden=!row.textContent.toLowerCase().includes(term));});
  document.getElementById('refresh-button').addEventListener('click',()=>loadSection(state.section));
  document.getElementById('theme-button').addEventListener('click',()=>{document.body.classList.toggle('dark');localStorage.setItem('naija-admin-dark',document.body.classList.contains('dark')?'1':'0');});
  document.getElementById('menu-toggle').addEventListener('click',()=>document.getElementById('sidebar').classList.toggle('open'));
  document.getElementById('sidebar-close').addEventListener('click',()=>document.getElementById('sidebar').classList.remove('open'));
  document.getElementById('notification-button').addEventListener('click',async()=>{try{const d=await api(`${ADMIN}/dashboard`);showModal('Latest activity',recentTable(d.recent_activity||[]));}catch(error){toast(error.message,true);}});
  document.getElementById('logout-button').addEventListener('click',async()=>{try{if(!state.csrf)await getCsrf();await fetch('/admin/session/logout',{method:'POST',credentials:'same-origin',headers:{'X-CSRF-Token':state.csrf}});}finally{state.access=null;window.location.replace('/admin/login');}});
  if(localStorage.getItem('naija-admin-dark')==='1')document.body.classList.add('dark');

  refreshAccess().then(()=>loadSection('overview')).catch(()=>window.location.replace('/admin/login?reason=session'));
})();
