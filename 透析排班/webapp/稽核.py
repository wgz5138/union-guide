# -*- coding: utf-8 -*-
"""
透析「稽核藥水 AK」每月自動排班程式  v0.3
===============================================================
v0.3 新增:
  • 快速模式（免上傳 Excel）：python 稽核.py --quick 2026-06
    直接讀「快速名冊.csv」(卡號, 姓名, 班型, 區, 組別) 排稽核，
    白/夜、一區/二區、週一三五/週二四六由網頁玉繡點選決定，不必解析班表。
    「組別」是 2026-08-10 補的欄位——之前快速模式完全不檢查這個人實際上
    週一三五還是週二四六，可能把只上二四六班的人排進週一三五的稽核格。
v0.2 新增:
  • 支援「班型覆蓋.csv」— 網頁 Stage 1 玉繡確認後寫入，程式優先採用
    格式: 卡號, 姓名, 班型（白班/夜班）
  • 稽核歷史可從外部 CSV 傳入（雲端學習用）

用法:  python 稽核.py <週班1.xls> [週班2.xls ...] [月份 例 2026-06]
        python 稽核.py --quick 2026-06            # 快速模式，讀 快速名冊.csv
"""
import os, sys, csv, re, traceback, unicodedata
from datetime import date, datetime, timedelta
import pandas as pd

BASE      = os.path.dirname(os.path.abspath(__file__))
F_ROSTER  = os.path.join(BASE, "組員名單.csv")
F_BEDS    = os.path.join(BASE, "床號分區.csv")
F_SHIFTS  = os.path.join(BASE, "不可印班別.csv")
F_HOLIDAY = os.path.join(BASE, "休診日.csv")
F_HISTORY = os.path.join(BASE, "稽核紀錄.csv")
F_SHIFT_OVERRIDE = os.path.join(BASE, "班型覆蓋.csv")   # ← Stage 1 玉繡確認的班型
F_QUICK   = os.path.join(BASE, "快速名冊.csv")           # ← 快速模式：卡號,姓名,班型,區,組別
OUT_DIR   = os.path.join(BASE, "輸出")
os.makedirs(OUT_DIR, exist_ok=True)

WARN = []
def warn(m): WARN.append(m)

def _read_rows(path):
    if not os.path.exists(path): return []
    try:
        with open(path, encoding="utf-8-sig") as f:
            return list(csv.DictReader(f))
    except Exception as e:
        warn(f"⚠ 讀取 {os.path.basename(path)} 失敗({e})"); return []

def load_beds():
    rows=_read_rows(F_BEDS); zone2area={}
    for r in rows:
        area=(r.get("區域類型") or "").strip(); bed=(r.get("床號") or "").strip()
        if area and bed: zone2area[bed]=area
    if not zone2area: warn("❌ 床號分區.csv 是空的或讀不到")
    return zone2area

def load_shifts():
    rows=_read_rows(F_SHIFTS); lst=[(r.get("班別") or "").strip() for r in rows]
    return [s for s in lst if s]

def _norm_shift_(s):
    """v3.57（跟 排班.py 同一顆蟲，同一天一起修）：班表 Excel 的「班別」欄若用中文
    輸入法手滑打成全形字母（例如全形「Ｎ」而不是半形「N」），is_excluded_shift()
    原本只對 len(tok)>=3 的代碼做模糊比對，大夜固定代碼「N」長度=1，完全只接受
    「一模一樣」的字串比對——全形Ｎ跟半形N螢幕上長得一模一樣，但 `"Ｎ"=="N"` 是
    False，比對失敗，大夜被當成正常班別放行。用 NFKC 正規化轉回半形再比對（半形
    字元正規化後不變，不影響既有行為）。"""
    return unicodedata.normalize("NFKC", (s or "").strip())

def load_holidays():
    rows=_read_rows(F_HOLIDAY); hs=set()
    for r in rows:
        s=(r.get("日期") or "").strip()
        if not s: continue
        try: hs.add(datetime.strptime(s[:10], "%Y-%m-%d").date())
        except Exception: warn(f"⚠ 休診日『{s}』格式不對，已略過")
    return hs

def load_roster():
    rows=_read_rows(F_ROSTER); seen=set(); roster=[]
    for r in rows:
        c=(r.get("卡號") or "").strip(); n=(r.get("姓名") or "").strip()
        if not c and not n: continue
        if (c,n) in seen: continue
        seen.add((c,n)); roster.append({"card":c,"name":n})
    if not roster: warn("❌ 組員名單.csv 是空的！")
    return roster

def load_shift_overrides():
    """讀玉繡在 Stage 1 確認的班型。回傳 {卡號: "白"/"夜", 姓名: "白"/"夜"}"""
    overrides = {}
    for r in _read_rows(F_SHIFT_OVERRIDE):
        card = (r.get("卡號") or "").strip()
        name = (r.get("姓名") or "").strip()
        typ  = (r.get("班型") or "").strip()
        if not typ or typ == "❓": continue
        mapped = "白" if "白" in typ else ("夜" if "夜" in typ else None)
        if mapped:
            if card: overrides[card] = mapped
            if name: overrides[name] = mapped
    return overrides

ZONE2AREA={}; SHIFT_EXCLUDE=[]; HOLIDAYS=set()

def _shift_tok_in(tok, s):
    """v3.50（獨立稽查低-19，跟 排班.py 同一顆蟲）：純數字-連字號代碼（如「1-9」）用
    子字串比對會被夾在別的班別碼裡誤配（例如「11-9」內含「1-9」子字串）。改成數字
    開頭/結尾時前後不能緊接著別的數字，才不會誤配。"""
    pat = re.escape(tok)
    if tok[:1].isdigit(): pat = r'(?<!\d)' + pat
    if tok[-1:].isdigit(): pat = pat + r'(?!\d)'
    return re.search(pat, s) is not None

def is_excluded_shift(s):
    s=_norm_shift_(s)
    if not s: return True
    for tok in SHIFT_EXCLUDE:
        tok=_norm_shift_(tok)
        if s==tok: return True
        if len(tok)>=3 and _shift_tok_in(tok, s): return True
    return False

def zone_area(zone):
    z=(zone or "").strip()
    return ZONE2AREA.get(z, "未知") if z else "空"

def _cell(df,r,c):
    if r<0 or r>=len(df) or c<0 or c>=df.shape[1]: return ""
    v=df.iat[r,c]; return "" if pd.isna(v) else str(v).strip()

# 抓不到日期時的診斷資訊（parse_sheet 逐分頁累積，parse_month 報錯時一起顯示）
PARSE_DIAG = []

def parse_date(v):
    if v is None: return None
    if isinstance(v,(pd.Timestamp,datetime)):
        try: return v.date()
        except Exception: return None
    s=str(v).strip()
    m=re.search(r"(\d{4})\D?(\d{1,2})\D(\d{1,2})(?!\d)", s) or re.search(r"(\d{4})\D?(\d{2})(\d{2})(?!\d)", s)
    if m:
        try: return date(int(m.group(1)),int(m.group(2)),int(m.group(3)))
        except Exception: return None
    # 民國年（3碼）：醫院班表連檔名都是「115.08.10~115.08.16.xls」這種民國格式，
    # 若表頭日期也用民國（115/8/10、115.08.10），舊版一律讀不到 → 整週排不出來。
    # 只有西元那兩個 pattern 都比不中才會走到這裡，所以不會影響原本正常的檔案。
    m=re.search(r"(?<!\d)(\d{3})\D(\d{1,2})\D(\d{1,2})(?!\d)", s)
    if m:
        y=int(m.group(1))
        if 100 <= y <= 200:          # 民國100~200年＝西元2011~2111，超出就不是民國年
            try: return date(y+1911, int(m.group(2)), int(m.group(3)))
            except Exception: return None
    return None

def parse_date_parts(v):
    """回傳 (完整date, (月,日))。
    抓得到年月日 → (date, None)；只抓得到月日 → (None, (m,d))；都沒有 → (None, None)。

    2026-08-06 真實案例：0810~0816 那張班表的日期格被打成「8月10日  缺31-33」
    ——有人把備註打進日期格，Excel 就把整格從日期型別變成純文字，而「8月10日」
    沒有年份，舊版一律讀不到。7 欄裡有 4 欄還是正常日期，偏偏第 1 欄壞掉，
    而 monday 取的正是第 1 欄 → 整週排不出來。
    這裡把「只有月日」也認出來當半成品，年份稍後由 parse_sheet 從同一張表裡
    **已經成功解析的日期**借過來（不是亂猜年份）。
    """
    d = parse_date(v)
    if d: return d, None
    if v is None: return None, None
    s = str(v).strip()
    # 中文「8月10日」——優先，最不會誤判
    m = re.search(r"(?<!\d)(\d{1,2})\s*月\s*(\d{1,2})\s*日", s)
    if not m:
        # 「8/10」這種只有月日的寫法（不含 8-10，避免把「缺31-33」這類備註誤判成日期）
        m = re.search(r"(?<!\d)(\d{1,2})/(\d{1,2})(?!\d)", s)
    if m:
        mo, dy = int(m.group(1)), int(m.group(2))
        if 1 <= mo <= 12 and 1 <= dy <= 31:
            return None, (mo, dy)
    return None, None


def _year_for(mo, dy, ref):
    """已知月日、缺年份時，挑一個離參考日期最近的年份（跨年也不會挑錯）。"""
    best = None
    for y in (ref.year - 1, ref.year, ref.year + 1):
        try: cand = date(y, mo, dy)
        except ValueError: continue
        if best is None or abs((cand - ref).days) < abs((best - ref).days):
            best = cand
    return best


def week_hint(path, sheet, today=None):
    """從『檔名』和『分頁名』推出這一週的起訖日，當作日期的備援來源。

    為什麼需要這個：班表是排班組產出的，藥水組管不到他們怎麼填。實際遇過日期格
    被打成「8月10日  缺31-33」變成純文字的情況；萬一哪天七格全被打上備註，
    表格內就完全借不到年份了。檔名（115.08.10~115.08.16.xls）與分頁名（0810~0816）
    是同一份檔案自帶的資訊，不需要任何人配合就能拿到。

    回傳 (起日, 迄日, 來源說明)；推不出來就 (None, None, "")。
    """
    today = today or date.today()
    base = os.path.basename(str(path or ""))
    # ① 檔名帶年份：115.08.10~115.08.16 / 2026-08-10~2026-08-16（民國3碼會自動+1911）
    ms = re.findall(r"(?<!\d)(\d{3,4})[.\-/](\d{1,2})[.\-/](\d{1,2})(?!\d)", base)
    got = []
    for y, mo, dy in ms:
        y = int(y)
        if y < 1911: y += 1911
        try: got.append(date(y, int(mo), int(dy)))
        except ValueError: pass
    if got:
        return min(got), (max(got) if len(got) > 1 else None), f"檔名「{base}」"
    # ② 分頁名只有月日：0810~0816 → 用今天挑最接近的年份
    ms = re.findall(r"(?<!\d)(\d{2})(\d{2})(?!\d)", str(sheet or ""))
    got = []
    for mo, dy in ms:
        mo, dy = int(mo), int(dy)
        if 1 <= mo <= 12 and 1 <= dy <= 31:
            d = _year_for(mo, dy, today)
            if d: got.append(d)
    if got:
        return min(got), (max(got) if len(got) > 1 else None), f"分頁名「{sheet}」"
    return None, None, ""


def parse_sheet(df, path_hint=None, sheet_hint=None):
    hr=None
    for i in range(len(df)):
        if _cell(df,i,0)=="卡號" and _cell(df,i,1)=="姓名": hr=i; break
    if hr is None: return {}, {}, {}, None
    blocks=[c for c in range(df.shape[1]) if _cell(df,hr,c)=="類別"]
    bdates=[]; parts=[]; seen_cells=[]
    for c in blocks:
        d=None; part=None; _seen=[]
        for rr in range(hr-1,hr-4,-1):
            _seen.append(_cell(df,rr,c))
            got,pt = parse_date_parts(df.iat[rr,c]) if 0<=rr<len(df) else (None,None)
            if got: d=got; break
            if pt and part is None: part=pt      # 先記著「只有月日」的半成品，繼續找完整的
        bdates.append(d); parts.append(part); seen_cells.append(_seen)
    # 第二輪：拿同一張表裡已經解析成功的日期當年份參考，補回只有月日的格子。
    # 參考點取「欄位距離最近」的那一個，跨年份（12月底接1月初）也不會挑錯年。
    if any(bdates) and not all(bdates):
        _resolved=[(i,d) for i,d in enumerate(bdates) if d]
        for i,(d,part) in enumerate(zip(bdates,parts)):
            if d or not part: continue
            _ri,_ref = min(_resolved, key=lambda t: abs(t[0]-i))
            _fixed = _year_for(part[0], part[1], _ref)
            if _fixed:
                bdates[i]=_fixed
                warn(f"ℹ 第{blocks[i]+1}欄日期格被打成純文字（只有月日），"
                     f"已依同表其他日期補回年份 → {_fixed}")
    # 第三輪：表格裡一格年份都借不到時，改用檔名／分頁名當年份參考。
    # （班表是排班組產的，我們管不到他們怎麼填，所以備援不能依賴表格內容。）
    _h1, _h2, _hsrc = week_hint(path_hint, sheet_hint)
    if _h1 and not all(bdates):
        for i,(d,part) in enumerate(zip(bdates,parts)):
            if d or not part: continue
            _fixed = _year_for(part[0], part[1], _h1)
            if _fixed:
                bdates[i]=_fixed
                warn(f"ℹ 第{blocks[i]+1}欄日期格是純文字且表內無其他日期可參考，"
                     f"已依{_hsrc}補回年份 → {_fixed}")
    # 第四輪（最後手段）：整排日期完全讀不到，但檔名/分頁名看得出這是哪一週，
    # 且「天數」剛好等於『類別』欄數 → 依序補上連續日期，並大聲提醒要人工核對。
    if not any(bdates) and _h1 and _h2 and blocks:
        _span = (_h2 - _h1).days + 1
        if _span == len(blocks):
            for i in range(len(blocks)):
                bdates[i] = _h1 + timedelta(days=i)
            warn(f"⚠ 這張班表的日期欄完全讀不到（可能整排都被打成文字），"
                 f"已改用{_hsrc}推算成 {_h1}～{_h2} 這 {_span} 天。"
                 f"**請務必核對下面表格的日期對不對再送出！**")
    # 第五輪（v3.51，2026-08-10真實事件，跟 排班.py 同一顆蟲同步修）：整份檔案的
    # 日期格全部完整合法，前面四層完全不會被觸發，但這份檔案根本是另外兩週前的
    # 舊資料——檔名/分頁名寫「115.08.10~115.08.16」，表格裡卻是「2026/07/27～
    # 2026/08/02」。過去完全沒有任何檢查，全靠人工肉眼比對格子內容才發現。
    _real_dates = [d for d in bdates if d]
    if _real_dates and _h1:
        _actual_min, _actual_max = min(_real_dates), max(_real_dates)
        _drift = min(abs((_actual_min - _h1).days), abs((_actual_max - _h1).days))
        if _drift > 3:
            _range_str = f"{_actual_min}" + (f"～{_actual_max}" if _actual_max != _actual_min else "")
            warn(f"⚠🚨 檔案週次不符：{_hsrc}顯示應該是 {_h1}"
                 f"{'～'+str(_h2) if _h2 else ''}這週，但表格裡實際讀到的日期是 "
                 f"{_range_str}（差了 {_drift} 天）。這極可能是排班組給錯檔案（例如誤用了"
                 f"舊週次的檔案），**請務必跟排班組核對清楚、確認這真的是這週的班表，"
                 f"再繼續排下去，不要直接送出！**")
    # 第六輪（v3.58，跟 排班.py 同一顆蟲同步修，2026-12-06真實事件：余怜緣下週大夜
    # 被排進印藥水候選人）：第五輪只檢查「整份檔案的日期範圍」合不合理，這次真正
    # 出包的是檔案內部——7個『類別』欄位理論上該對應一週7個不同的日子，但其中一欄
    # 的日期格被複製貼上成跟另一欄一模一樣，兩欄範圍起訖完全正常、第五輪不會觸發。
    # 下面 status.setdefault(card,{})[d]=... 用「日期」當 key，兩欄解出同一個日期時，
    # 後面處理的那欄會直接覆蓋前面那欄的班別資料，完全靜默沒有任何錯誤。這裡先比對
    # bdates 有沒有重複日期，抓到了就大聲擋下來。
    _date_cols = {}
    for _i, _d in enumerate(bdates):
        if _d: _date_cols.setdefault(_d, []).append(blocks[_i] + 1)
    _dup_dates = {d: cs for d, cs in _date_cols.items() if len(cs) > 1}
    if _dup_dates:
        _dup_desc = "；".join(f"第{'、'.join(str(c) for c in cs)}欄都被讀成 {d}"
                               for d, cs in _dup_dates.items())
        warn(f"⚠🚨 班表日期重複：{_dup_desc}。一週7天理論上該是7個不同的日期，"
             f"這極可能是排班組填表時其中一欄的日期複製貼上忘記改、或打錯——"
             f"這些重複的欄位目前會**互相蓋掉彼此的班別資料**（後面欄位的班別會蓋過"
             f"前面欄位的，可能讓某人某天真實的大夜/副值班別被洗成別天的白班資料，"
             f"完全沒有任何錯誤訊息），**請務必跟排班組核對清楚每一欄的日期，"
             f"確認無誤後再繼續排下去，不要直接送出！**")
    # 兩輪都補不起來的欄位才列進診斷（給「抓不到日期」的錯誤訊息用）
    _diag=[]
    for i,c in enumerate(blocks):
        if bdates[i] is not None or len(_diag)>=3: continue
        _shown=[x for x in seen_cells[i] if x] or ["(上面幾格都是空的)"]
        _diag.append(f"第{c+1}欄上方讀到 {_shown}")
    if not any(bdates):
        PARSE_DIAG.append(f"表頭第{hr+1}列、{len(blocks)}個『類別』欄，但一個日期都讀不到"
                          + ("：" + "；".join(_diag) if _diag else ""))
    status={}; name_of={}; by_name={}
    for r in range(hr+1,len(df)):
        card=_cell(df,r,0); name=_cell(df,r,1)
        if not card and not name: continue
        if card and name: name_of[card]=name; by_name.setdefault(name,card)
        if not card: continue
        for c,d in zip(blocks,bdates):
            if d is None: continue
            status.setdefault(card,{})[d]=(_cell(df,r,c),_cell(df,r,c+1),_cell(df,r,c+2))
    monday=bdates[0] if bdates and bdates[0] else None
    return status, name_of, by_name, monday

def parse_month(paths, want_month):
    sheets=[]
    for path in paths:
        try: xls=pd.ExcelFile(path)
        except Exception as e: warn(f"⚠ 打不開檔案 {os.path.basename(path)}({e})"); continue
        for sn in xls.sheet_names:
            try: df=pd.read_excel(path, sheet_name=sn, header=None)
            except Exception as e: warn(f"⚠ {os.path.basename(path)} 分頁「{sn}」讀取失敗({e})"); continue
            st,no,bn,mon=parse_sheet(df, path, sn)
            if mon: sheets.append((mon,st,no,bn,f"{os.path.basename(path)}#{sn}"))
    if not sheets:
        # 不要只丟一句「抓不到」——把每個分頁實際讀到什麼講出來，才查得下去
        _hint = ("\n   " + "\n   ".join(PARSE_DIAG[:5])) if PARSE_DIAG else ""
        raise RuntimeError("所有檔案都抓不到表頭或日期，請確認是正確的小班檔。"
                           "最常見原因：①這個月班表還沒填（只開了空表）②日期格式跟以往不同。"
                           + _hint)
    sheets.sort(key=lambda x:x[0])
    if want_month is None:
        last=sheets[-1][0]; want_month=(last.year, last.month)
    yy,mm=want_month
    def touches_month(mon):
        for i in range(7):
            d=mon+timedelta(days=i)
            if d.year==yy and d.month==mm: return True
        return False
    month_sheets=[s for s in sheets if touches_month(s[0])]
    if not month_sheets:
        raise RuntimeError(f"找不到 {yy}-{mm:02d} 月份的分頁，請確認月份或檔案")
    month_status={}; name_of={}; by_name={}
    for mon,st,no,bn,sn in month_sheets:
        name_of.update(no)
        for n,c in bn.items(): by_name.setdefault(n,c)
        for card,days in st.items():
            for d,rec in days.items():
                if d.year==yy and d.month==mm:
                    month_status.setdefault(card,{})[d]=rec
    # v3.41：「當月第一週」要挑「主要落在目標月」的那一張，不是單純第一張。
    # 舊版 touches_month() 只要一週有任一天落在目標月就算數，所以判斷7月時
    # 「0629~0705」會被當成第一週——其中6/29、6/30 有2天屬於6月，卻整整7天
    # 都被拿去數白/夜班與判分區，班型/區域可能被上個月的班表帶偏。
    def _days_in_month(mon):
        return sum(1 for i in range(7)
                   if (mon+timedelta(days=i)).year==yy and (mon+timedelta(days=i)).month==mm)
    _first = max(month_sheets, key=lambda s: (_days_in_month(s[0]), -s[0].toordinal()))
    first_week_monday=_first[0]
    first_week_status=_first[1]
    return month_status, name_of, by_name, (yy,mm), first_week_monday, first_week_status

def match_members(roster, month_status, name_of, by_name):
    members=[]
    for m in roster:
        card,name=m["card"],m["name"]
        if card and card in month_status:
            members.append({"card":card,"name":name or name_of.get(card,name)})
        elif name and name in by_name and by_name[name] in month_status:
            nc=by_name[name]
            warn(f"⚠ 「{name}」卡號 {card or '(空)'} → 班表 {nc}(姓名補抓)")
            members.append({"card":nc,"name":name})
        else:
            warn(f"❌ 名單上的「{name}({card})」這個月小班找不到 → 離職/換人/整月休假?(本月略過)")
    return members

W135_WD={0,2,4}; W246_WD={1,3,5}

def _count_shifts(card, status):
    """數某人在某份班表(週/月)裡的白班/夜班天數、有沒有出現在W135/W246的日子。
    抽成共用函式，讓 classify() 對『第一週資料』跟『全月備援』用同一套算法，
    避免像 2026-08-10 獨立稽查抓到的那種「area有備援、白夜判斷沒有」的不對稱。"""
    white=night=0; w135=w246=False
    for d,(cat,shift,zone) in status.get(card,{}).items():
        s=(shift or "").strip()
        if is_excluded_shift(s): continue
        if s.startswith("D"): white+=1
        elif s.startswith("E"): night+=1
        if d.weekday() in W135_WD: w135=True
        if d.weekday() in W246_WD: w246=True
    return white,night,w135,w246

def classify(members, month_status, first_week_status, overrides=None):
    """回傳 info[card] = {type:'白'/'夜'/None, area, w135, w246, ...}
       overrides: {card_or_name: '白'/'夜'} — 玉繡在 Stage 1 手動確認的班型，優先採用。
    """
    if overrides is None: overrides = {}
    info={}
    for m in members:
        c=m["card"]; nm=m["name"]
        src = first_week_status if first_week_status.get(c) else month_status
        white,night,w135,w246 = _count_shifts(c, src)
        # 2026-08-10 獨立稽查實測發現：分區(area)判斷本來就有「第一週判不出來就退回
        # 全月統計」的備援（見下面 area 那段），但白/夜判斷跟w135/w246沒有對等的
        # 備援——如果第一週剛好整週都是連假/特休等排除班別，white=night=0，
        # typ直接卡在None，即使全月其他週明顯是白班或夜班，也會被誤判成本月完全
        # 排不進任何格，還會連帶汙染下個月的公平分數（hist_rest被灌水）。用
        # 全月資料(month_status)重算一次，跟area用同一套備援邏輯。
        if white==0 and night==0:
            white,night,w135,w246 = _count_shifts(c, month_status)
        # 自動判斷（平手算白）
        if white==0 and night==0: typ=None
        elif white>=night: typ="白"
        else: typ="夜"
        # 玉繡覆蓋優先
        if c in overrides: typ=overrides[c]
        elif nm in overrides: typ=overrides[nm]
        area=_area_of(c, src)
        if area=="未知": area=_area_of_month(c, month_status)
        info[c]={"type":typ,"area":area,"w135":w135,"w246":w246,
                 "white":white,"night":night,"name":nm}
    return info

def _area_of(card, week_status):
    cnt={}
    for d,(cat,shift,zone) in week_status.get(card,{}).items():
        if is_excluded_shift((shift or "").strip()): continue
        a=zone_area(zone)
        if a in ("一區","二區"): cnt[a]=cnt.get(a,0)+1
    if not cnt: return "未知"
    return max(cnt, key=cnt.get)

def _area_of_month(card, month_status):
    cnt={}
    for d,(cat,shift,zone) in month_status.get(card,{}).items():
        if is_excluded_shift((shift or "").strip()): continue
        a=zone_area(zone)
        if a in ("一區","二區"): cnt[a]=cnt.get(a,0)+1
    if not cnt: return "未知"
    return max(cnt, key=cnt.get)

# ── 命令列月份參數解析（v3.50 修）─────────────────────────────
# ⚠ 這裡曾經是一個「高嚴重度、完全靜默」的 bug：app.py 從 v3.41 起改傳**民國**
#   格式（115-08），但底下原本寫的是 re.fullmatch(r"\d{4}\D?\d{1,2}")，`\d{4}`
#   吃不到 3 碼民國年 → 永遠比不中 → want=None →
#     Excel 模式：parse_month() 自己挑「最後一個分頁所屬的月份」
#     快速模式：改用 date.today() 當月份
#   實測 `python 稽核.py m.xlsx 115-08` 會排出 **115-09** 的名單，卻被 app.py
#   貼上使用者選的月份標籤送上雲端；load_history(skip_month=) 也跟著排除錯的
#   月份，公平分數 15 人中 6 人偏差 ±2。畫面上完全看不出來。
MONTH_ARG_RE = re.compile(r"^\d{3,4}\D?\d{1,2}$")

def parse_month_arg(s):
    """月份參數 → (西元年, 月)。民國(115-08)與西元(2026-08)都接受；認不出回 None。"""
    m = re.search(r"(\d{3,4})\D?(\d{1,2})", str(s or ""))
    if not m: return None
    y, mo = int(m.group(1)), int(m.group(2))
    if y < 1911: y += 1911               # 民國 → 西元
    if not (1 <= mo <= 12) or not (2000 <= y <= 2200): return None
    return (y, mo)

def month_tag(yy, mm):
    """月份鍵一律用**民國**格式（例：2026-07 → 115-07）。

    v3.41 修正：舊版直接用西元 f"{yy}-{mm:02d}" 產生 tag，但 稽核紀錄.csv / 雲端
    「稽核歷史」裡從 114-09 到 115-07 全部都是民國格式。兩邊對不起來造成兩個問題：
      ① load_history(skip_month="2026-07") 比不到任何一列 → 本月已記錄的結果沒被
         排除、直接混進「歷史」重算，公平分數實測偏差達 ±2（足以改變誰被排到）
      ② 更嚴重：下次送雲端會用 "2026-07" 當 key，於是同一個月在雲端同時存在
         "115-07" 與 "2026-07" 兩把鍵，writeHistory_ 只會刪掉同名那把 →
         **每個人被計算兩次**
    改成統一輸出民國，跟既有資料一致，不需要動到雲端任何一列（鐵律二）。
    """
    return f"{int(yy) - 1911}-{int(mm):02d}"

def load_history(skip_month=None):
    cnt={}; rest={}
    for r in _read_rows(F_HISTORY):
        if r.get("月份")==skip_month: continue
        c=r.get("卡號"); st=r.get("狀態")
        if st=="稽核": cnt[c]=cnt.get(c,0)+1
        elif st=="休":  rest[c]=rest.get(c,0)+1
    return cnt, rest

AREAS=["一區","二區"]; GROUPS=["W135","W246"]; SHIFTS=[1,2,3]
BAND=["","第一班","第二班","第三班"]

def assign(members, info, hist_cnt, hist_rest=None):
    if hist_rest is None: hist_rest = {}
    cards=[m["card"] for m in members]
    idx={c:i for i,c in enumerate(cards)}
    # 公平排序：印次數 - 休息次數，負值越大（休越多）越優先稽核
    cost={c: hist_cnt.get(c,0) - hist_rest.get(c,0) for c in cards}
    n_white=sum(1 for c in cards if info[c]["type"]=="白")
    n_night=sum(1 for c in cards if info[c]["type"]=="夜")
    # 白班優先排第二班；白班人數不足以填滿「第一班+第二班」時，才允許小夜補第二班。
    # v3.41 修正：舊版寫 `n_white < n_night`（拿白班人數跟夜班人數比），比錯基準——
    # 真正該比的是「第一班+第二班總共需要幾個白班格」= 區數×組數×2。實測 2026-07：
    # 白7人/夜7人 → 7<7 為 False → 第二班鎖死只能白班 → 8個白班格只有7個白班人 →
    # 二區W246第二班直接❌排不出，同時3位夜班同仁整月閒置被記成「休」。
    n_white_slots = len(AREAS) * len(GROUPS) * 2   # 第一班 + 第二班
    allow_night_band2 = n_white < n_white_slots
    slots=[(a,g,s) for a in AREAS for g in GROUPS for s in SHIFTS]
    def need_type(s):
        if s==3: return "夜"
        if s==2: return "白或夜" if allow_night_band2 else "白"
        return "白"
    def type_ok(c,s):
        t=info[c]["type"]; nt=need_type(s)
        if t is None: return False
        if nt=="夜": return t=="夜"
        if nt=="白": return t=="白"
        return True
    # v3.41：真的檢查「這個人到底上不上週一三五 / 週二四六」。
    # 舊版 classify() 有算 w135/w246 存進 info，但 cands() 根本沒收 g 這個參數，
    # 整段是死碼——W135/W246 的分配純粹由排序 tie-break 決定，跟本人哪幾天在院無關，
    # 可能把只上週二四六的人排到「週一三五」的稽核位置。
    # 相容性：快速模式的 info 沒有 w135/w246 這兩個 key（從沒實作過），
    # 用 .get(..., True) 預設放行，避免快速模式整個排不出來。
    def group_ok(c, g):
        key = "w135" if g == "W135" else "w246"
        return bool(info[c].get(key, True))
    def cands(a,g,s,cross):
        res=[]
        for c in cards:
            if c in used: continue
            if not type_ok(c,s): continue
            if not group_ok(c,g): continue
            if (info[c]["area"]==a) == cross: continue
            res.append(c)
        return res
    def pick(a,g,s,cross):
        pool=cands(a,g,s,cross)
        pool.sort(key=lambda c:(cost[c], idx[c]))
        return pool[0] if pool else None
    assigned={}; used=set(); crossed=set()
    order=sorted(slots, key=lambda sl: len(cands(sl[0],sl[1],sl[2],False)))
    for sl in order:
        c=pick(sl[0],sl[1],sl[2],False)
        if c is not None: assigned[sl]=c; used.add(c)
    for sl in slots:
        if sl in assigned: continue
        c=pick(sl[0],sl[1],sl[2],True)
        if c is not None:
            assigned[sl]=c; used.add(c); crossed.add(sl)
            # v3.41：警告加上組別，玉繡才看得出是週一三五還是週二四六那一格
            warn(f"※ {sl[0]} {sl[1]} 第{sl[2]}班 本區排不出 → 跨區借「{info[c].get('name','')}」")
    # v3.41：組別限制若造成排不出，自動放寬該限制再補一輪（寧可排到人、也不要留❌）
    _relaxed=set()
    if any(sl not in assigned for sl in slots):
        def cands_nogroup(a,s,cross):
            return [c for c in cards
                    if c not in used and type_ok(c,s) and ((info[c]["area"]==a) != cross)]
        for sl in slots:
            if sl in assigned: continue
            for _cross in (False, True):
                pool=cands_nogroup(sl[0],sl[2],_cross)
                pool.sort(key=lambda c:(cost[c], idx[c]))
                if pool:
                    c=pool[0]; assigned[sl]=c; used.add(c); _relaxed.add(sl)
                    if _cross: crossed.add(sl)
                    warn(f"※ {sl[0]} {sl[1]} 第{sl[2]}班 依組別（{sl[1]}）排不出 → "
                         f"放寬組別限制安排「{info[c].get('name','')}」，請確認她那幾天有沒有上班")
                    break
    for sl in slots:
        if sl not in assigned:
            warn(f"❌ {sl[0]} {sl[1]} 第{sl[2]}班 完全排不出人，請人工處理")
    return slots, assigned, used, crossed

def emit(members, info, slots, assigned, used, crossed, hist_cnt, hist_rest, tag,
         name_of=None, fw_mon=None):
    """共用輸出：螢幕表格 + Excel + 文字 + 稽核紀錄 CSV。
       Excel 模式與快速模式皆呼叫此函式，產出格式完全一致。"""
    name_of = name_of or {}
    nm=lambda c: ({m["card"]:m["name"] for m in members}).get(c) or name_of.get(c,c)
    def disp(a,g,s):
        c=assigned.get((a,g,s))
        if not c: return "❌排不出"
        return nm(c) + ("(跨區)" if (a,g,s) in crossed else "")
    rest_members=[m["card"] for m in members if m["card"] not in used]

    head = f"（第一週起 {fw_mon}）" if fw_mon else "（快速點選模式）"
    print(f"\n■ 月份：{tag}{head}")
    print(f"■ 規則：每月12位｜白班→一二班、小夜→三班｜分區看第一週小班\n")
    print("="*14+f"  {tag} 稽核藥水 AK 名單  "+"="*14)
    for a in AREAS:
        print(f"\n【{a}】")
        for g in GROUPS:
            gl = "週一三五" if g=="W135" else "週二四六"
            cells=[f"{BAND[s]}:{disp(a,g,s)}" for s in SHIFTS]
            print(f"  {gl}　"+"　".join(cells))
    print("\n本月休息:", "、".join(nm(c) for c in rest_members) or "無",
          f"（{len(rest_members)} 人）")

    print("\n【公平累計】(含本月)")
    nc=dict(hist_cnt); nr=dict(hist_rest)
    for c in used: nc[c]=nc.get(c,0)+1
    for c in rest_members: nr[c]=nr.get(c,0)+1
    for m in sorted(members, key=lambda m:nc.get(m["card"],0)):
        c=m["card"]; mk="稽核" if c in used else "休息"
        ty=info[c]["type"] or "—"; ar=info[c]["area"]
        print(f'  {m["name"]:<5} 稽{nc.get(c,0):>2} 休{nr.get(c,0):>2}  本月:{mk}（{ty}/{ar}）')

    if WARN:
        print("\n【提醒/警告】")
        for w in WARN: print("  "+w)

    rows_out=[]
    for a in AREAS:
        for g in GROUPS:
            gl="週一三五" if g=="W135" else "週二四六"
            for s in SHIFTS:
                rows_out.append({"區":a,"組":gl,"班次":BAND[s],"稽核者":disp(a,g,s)})
    out_x=os.path.join(OUT_DIR,f"稽核名單_{tag}.xlsx")
    try:
        pd.DataFrame(rows_out).to_excel(out_x, index=False); print(f"\n✔ Excel：{out_x}")
    except Exception as e: warn(f"⚠ 寫 Excel 失敗：{e}")

    lines=[f"📋 {tag} 稽核藥水 AK 名單",""]
    for a in AREAS:
        lines.append(f"《{a}》")
        for g in GROUPS:
            gl="週一三五" if g=="W135" else "週二四六"
            parts=[f"{BAND[s]}:{disp(a,g,s)}" for s in SHIFTS]
            lines.append(f"　{gl}　"+"　".join(parts))
    lines+=["","休息:"+("、".join(nm(c) for c in rest_members) or "無")]
    out_t=os.path.join(OUT_DIR,f"稽核名單_{tag}.txt")
    try:
        with open(out_t,"w",encoding="utf-8") as f: f.write("\n".join(lines))
        print(f"✔ 文字(可貼LINE)：{out_t}")
    except Exception as e: warn(f"⚠ 寫文字檔失敗：{e}")

    # 輸出稽核紀錄 CSV（供雲端歷史同步）
    out_h=os.path.join(OUT_DIR,f"稽核紀錄_輸出.csv")
    all_hist_rows=[]
    keep=[r for r in _read_rows(F_HISTORY) if r.get("月份")!=tag]
    for m in members:
        c=m["card"]; st="稽核" if c in used else "休"
        pos=""
        for k,v in assigned.items():
            if v==c:
                # v3.56（獨立稽查agent中-2）：以前「位置」只存 區/組別/班次，第二班允許
                # 白班人力不夠時讓夜班人代（allow_night_band2），所以光看班次猜不出這個
                # 人真正的班型——app.py fetch_last_audit_prefill() 舊版靠「第三班=小夜、
                # 其他一律白班」猜，代第二班的夜班人下個月會被誤判成白班。這裡把
                # info[c]["type"]（排這個月當下算出來的真正班型，白/夜）一起存進第4段，
                # 下個月快速模式帶入時直接讀這段，不用再猜。
                pos=f"{k[0]}/{'週一三五' if k[1]=='W135' else '週二四六'}/{BAND[k[2]]}/{info[c]['type'] or ''}"
                break
        row={"月份":tag,"卡號":c,"姓名":m["name"],"狀態":st,"位置":pos}
        keep.append(row); all_hist_rows.append(row)
    try:
        with open(F_HISTORY,"w",newline="",encoding="utf-8-sig") as f:
            w=csv.DictWriter(f,fieldnames=["月份","卡號","姓名","狀態","位置"]); w.writeheader()
            for r in keep: w.writerow(r)
        # 另輸出「本月新增」到輸出目錄，app.py 讀取後送到雲端
        with open(out_h,"w",newline="",encoding="utf-8-sig") as f:
            w=csv.DictWriter(f,fieldnames=["月份","卡號","姓名","狀態","位置"]); w.writeheader()
            for r in all_hist_rows: w.writerow(r)
    except Exception as e:
        print(f"⚠ 寫稽核紀錄失敗：{e}")


def run():
    """Excel 模式：解析班表 → 猜白/夜＋區 → 排稽核。"""
    args=sys.argv[1:]
    files=[a for a in args if a.lower().endswith((".xls",".xlsx"))]
    month_args=[a for a in args if MONTH_ARG_RE.fullmatch(a)]
    missing=[f for f in files if not os.path.exists(f)]
    if not files or missing:
        if missing: print("❌ 找不到這些檔案：" + "、".join(missing))
        print("用法: python 稽核.py <週班1.xls> [週班2.xls ...] [月份 例 2026-06]")
        return

    global ZONE2AREA, SHIFT_EXCLUDE, HOLIDAYS
    ZONE2AREA=load_beds(); SHIFT_EXCLUDE=load_shifts(); HOLIDAYS=load_holidays()

    want=None
    if month_args:
        want = parse_month_arg(month_args[0])
        if want is None:
            warn(f"⚠ 月份參數『{month_args[0]}』認不得，改由班表自行判斷月份")

    try:
        month_status,name_of,by_name,(yy,mm),fw_mon,fw_status=parse_month(files, want)
    except Exception as e:
        print(f"❌ 讀班表失敗：{e}"); return

    roster=load_roster()
    members=match_members(roster, month_status, name_of, by_name)

    # 載入班型覆蓋（玉繡 Stage 1 確認）
    overrides = load_shift_overrides()
    if overrides:
        print(f"ℹ 套用班型覆蓋：{len(overrides)} 人")

    info=classify(members, month_status, fw_status, overrides)
    tag=month_tag(yy, mm)
    hist_cnt,hist_rest=load_history(skip_month=tag)
    slots,assigned,used,crossed=assign(members, info, hist_cnt, hist_rest)
    emit(members, info, slots, assigned, used, crossed, hist_cnt, hist_rest, tag,
         name_of=name_of, fw_mon=fw_mon)


def run_quick(month_arg):
    """快速模式：讀 快速名冊.csv（卡號,姓名,班型,區,組別）直接排稽核，不必解析班表。

    2026-08-10 獨立稽查實測發現：快速模式的 info 從沒帶過 w135/w246，
    `assign()` 裡的 `group_ok()` 只好對這條路徑一律 `.get(key, True)` 放行——
    等於完全不檢查「這人到底是上週一三五還是週二四六」，可能把只上二四六班的人
    排進週一三五的稽核格，而且因為 group_ok 從沒失敗過，連既有的『排不出才放寬』
    警告都不會被觸發，玉繡完全看不出來。新增「組別」欄補上這個檢查。"""
    rows=_read_rows(F_QUICK)
    if not rows:
        print("❌ 找不到『快速名冊.csv』或內容是空的。"); return

    parsed = parse_month_arg(month_arg) if month_arg else None
    if parsed:
        yy, mm = parsed
    else:
        if month_arg:
            warn(f"⚠ 月份參數『{month_arg}』認不得，改用今天的月份")
        t=date.today(); yy,mm=t.year,t.month
    tag=month_tag(yy, mm)

    members=[]; info={}; seen=set()
    for r in rows:
        card=(r.get("卡號") or "").strip(); name=(r.get("姓名") or "").strip()
        typ_raw=(r.get("班型") or "").strip(); area=(r.get("區") or "").strip()
        grp_raw=(r.get("組別") or "").strip()
        if not card and not name: continue
        key=card or name
        if key in seen: continue
        seen.add(key)
        typ = "白" if "白" in typ_raw else ("夜" if ("夜" in typ_raw or "小夜" in typ_raw) else None)
        if area not in ("一區","二區"):
            warn(f"⚠ 「{name}」的區『{area}』不是一區/二區，本月可能排不進去")
        # 「組別」欄是這次新增的，舊版存的快速名冊.csv沒有這欄——沒有這欄時退回
        # 舊行為（兩組都放行），不強迫舊資料重填；欄位存在但這個人沒填/填不懂時，
        # 明確跳警告而不是默默放行，讓玉繡知道這個人沒被真正檢查過組別。
        if "組別" not in r:
            w135=w246=True
        elif grp_raw=="週一三五": w135,w246=True,False
        elif grp_raw=="週二四六": w135,w246=False,True
        elif grp_raw in ("不限","兩者皆可","皆可"): w135=w246=True
        else:
            warn(f"⚠ 「{name}」的組別『{grp_raw}』看不懂，本次視為「不限」——"
                 f"請補成「週一三五」或「週二四六」，不然沒辦法真的檢查這人上班日對不對")
            w135=w246=True
        members.append({"card":key,"name":name})
        info[key]={"type":typ,"area":area,"w135":w135,"w246":w246,"name":name}

    print(f"ℹ 快速點選模式：{len(members)} 人")
    hist_cnt,hist_rest=load_history(skip_month=tag)
    slots,assigned,used,crossed=assign(members, info, hist_cnt, hist_rest)
    emit(members, info, slots, assigned, used, crossed, hist_cnt, hist_rest, tag)


def main():
    try:
        if "--quick" in sys.argv[1:]:
            month_args=[a for a in sys.argv[1:] if MONTH_ARG_RE.fullmatch(a)]
            run_quick(month_args[0] if month_args else None)
        else:
            run()
    except Exception as e:
        print("\n❌ 程式遇到沒預期到的狀況，但已幫你攔下來(不會弄壞檔案)。")
        print("   錯誤訊息：", e); traceback.print_exc()

if __name__=="__main__":
    main()
