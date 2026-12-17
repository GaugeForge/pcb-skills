// 嘉立创 SMT 详情页（https://www.jlc-smt.com/lcsc/detail/<C编号>.html）的供料摘录。
// 用法：浏览器打开详情页，用页面里执行 JS 的工具（例如 Chrome 扩展的 javascript_tool）把整段贴进去跑，前面加 `await `（不 await 只拿到 {}）。
// 它等页面数据真的加载完（从页面组件读到 stockNum、canPreSaleStockNum）才记，避免把没加载完的默认 0 当缺货；
// 遇到滑块或访问验证就直接返回 verify: true，什么都不点。
// 返回 JSON：编号、型号、品牌、封装、库存总量、可买进私有库、库类型、价格标题、带时间的页面摘录和它的 SHA-256。
// 每条也存进 localStorage 的 smt_check（同一个浏览器里逐页累积，最后一次取出）。页面之间的间隔由调用方控制，等多久见 ../references/browser.md。
(async () => {
  const code = location.pathname.match(/detail\/(C\d+)\.html/)[1];
  const t0 = Date.now();
  let st = '', body = '', live = null;
  const stockSpan = () => {
    const h = [...document.querySelectorAll('h3')].find(x => x.innerText.trim() === '库存总量');
    return h && h.nextElementSibling ? h.nextElementSibling.innerText.trim() : '';
  };
  // 库存接口返回的数挂在"购买"那块区域的 React 组件属性里
  const liveData = () => {
    try {
      const sec = [...document.querySelectorAll('section')].find(x => /mail-or-buy/.test(x.className));
      let f = sec[Object.keys(sec).find(k => k.startsWith('__reactFiber$'))];
      for (let i = 0; f && i < 40; i++, f = f.return) {
        const p = f.memoizedProps;
        if (p && typeof p === 'object') {
          for (const v of Object.values(p)) {
            if (v && typeof v === 'object' && 'canPreSaleStockNum' in v) return { stockNum: v.stockNum, canPreSaleStockNum: v.canPreSaleStockNum };
          }
        }
      }
    } catch (e) { /* 页面结构变了就读不到，按没加载处理 */ }
    return null;
  };
  while (Date.now() - t0 < 22000) {
    body = document.body ? document.body.innerText : '';
    if (/Access Verification|访问验证|拖动滑块|请完成验证/.test(body)) return JSON.stringify({ code, verify: true });
    st = stockSpan();
    live = liveData();
    if (live && Date.now() - t0 > 9000 && /^[0-9,]+\s*PCS$/.test(st) && !/加载中/.test(body)) {
      if (!/^0\s*PCS$/.test(st) || Date.now() - t0 > 15000) break;
    }
    await new Promise(r => setTimeout(r, 1000));
  }
  if (!live) return JSON.stringify({ code, hydrated: false, st });   // 没加载上：重开这一页再跑，别记成缺货
  const dd = n => {
    const d = [...document.querySelectorAll('dt')].find(x => x.innerText.trim() === n);
    return d && d.nextElementSibling ? d.nextElementSibling.innerText.trim() : '';
  };
  const brand = dd('品牌名称'), mpn = dd('厂家型号'), cc = dd('商品编号'), pkg = dd('商品封装');
  const ph = [...document.querySelectorAll('h3')].find(x => /阶梯价格|参考价/.test(x.innerText.trim()));
  const ts = new Date().toISOString();
  const q = s => s.replace(/\s+/g, ' ').trim();
  const L = [ts, 'https://www.jlc-smt.com/lcsc/detail/' + code + '.html',
    '品牌名称: ' + brand, '厂家型号: ' + mpn, '商品编号: ' + cc, '商品封装: ' + pkg];
  if (ph) {
    L.push('价格标题: ' + ph.innerText.trim());
    const nx = ph.nextElementSibling;
    if (nx && nx.tagName === 'TABLE') for (const r of nx.querySelectorAll('tr')) L.push('  ' + [...r.children].map(c => q(c.innerText)).join(' | '));
    else if (nx) L.push('  ' + q(nx.innerText));
  }
  L.push('库存总量: ' + st, '可买进私有库: ' + live.canPreSaleStockNum);
  let lib = null;
  try { lib = window.__NEXT_DATA__.props.pageProps.goodsDetailVO.orderLibraryType; } catch (e) { /* 读不到就留空 */ }
  L.push('库类型: ' + lib);
  const text = L.join('\n') + '\n';
  const sha = [...new Uint8Array(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text)))]
    .map(b => b.toString(16).padStart(2, '0')).join('');
  const rec = { code, ok: cc === code, stock: parseInt(st.replace(/[^0-9]/g, '') || '-1'), canPreSale: live.canPreSaleStockNum,
    heading: ph ? ph.innerText.trim() : '', brand, mpn, pkg, lib, ts, sha, text };
  const all = JSON.parse(localStorage.getItem('smt_check') || '{}');
  all[code] = rec;
  localStorage.setItem('smt_check', JSON.stringify(all));
  return JSON.stringify(rec);
})()
