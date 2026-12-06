# -*- coding: utf-8 -*-
"""
透析「印藥水(列印備物清單)」每週自動排班程式  v0.4
===============================================================
v0.4 重點(納入組長 2026-06-10 回覆):
  • EP1☆ 改為不可印(可能被通知放假);病房/ICU/大夜/長假「都算休息」進公平輪序;
    跨區從「組員較多的區」借人;印兩次盡量間隔、同日一+二也允許。
v0.3 重點:
  • 採用已驗證的正確邏輯:名單按「治療日」、白班印前1個治療日、小夜印前2個治療日,
    跨週末/連假會跳過(不是死板的日曆減1/2);名單窗口=星期二~下週一。
  • 床號分區、組員、不可印班別、休診日(連假)全部「設定檔化」,可用 Excel 編輯,
    程式啟動會自動建立預設檔。要開「第三洗腎室」只要在床號檔加『三區』的列即可。
  • 全面防呆:未知床號會警告(不默默漏人)、排不出的格子留白標❌、連假自動跳過、
    卡號變更用姓名補抓、重複/缺檔/壞資料都給友善訊息不當機。

用法:  python 排班.py <班表.xls> [分頁名稱]
        分頁不填 → 自動用最後一個分頁(最新一週)
"""
import os, sys, csv, re, traceback, unicodedata
from datetime import date, datetime, timedelta
import pandas as pd

# ===================== 路徑 =====================
BASE = os.path.dirname(os.path.abspath(__file__))
F_ROSTER  = os.path.join(BASE, "組員名單.csv")
F_BEDS    = os.path.join(BASE, "床號分區.csv")
F_SHIFTS  = os.path.join(BASE, "不可印班別.csv")
F_HOLIDAY = os.path.join(BASE, "休診日.csv")
F_HISTORY = os.path.join(BASE, "排班紀錄.csv")
F_README  = os.path.join(BASE, "設定說明.txt")
F_FORCE   = os.path.join(BASE, "強制可印.csv")   # 本週放假但仍可印藥水的人（玉繡手動指定）
OUT_DIR   = os.path.join(BASE, "輸出")
os.makedirs(OUT_DIR, exist_ok=True)

WARN = []                       # 警告訊息
def warn(msg): WARN.append(msg)

# ===================== 預設設定(第一次跑自動建立) =====================
DEF_ROSTER = [
    ("5379","巫佳容"),("G343","高翠盈"),("6663","劉于甄"),("6344","林欣儀"),
    ("A029","于淑鳳"),("G461","陳葒萍"),("A019","顏凰任"),("4710","廖緗玗"),
    ("4162","張雅雯"),("4890","潘冠秀"),("G645","黃怡璇"),("4825","王乃君"),
    ("4243","黃莉婷"),("6412","余伶緣"),("4281","邱玉繡"),
]
# (區域類型, 床號, 盡量避開Y/N)   區域類型=一區/二區/三區… 或 排除/勤務
DEF_BEDS = [
    ("一區","1-3,21","N"),("一區","5-8","N"),("一區","9-12","N"),("一區","13-17","N"),
    ("一區","18-20","N"),("一區","22-23","Y"),("一區","29-30","Y"),
    ("一區","25-28","N"),("一區","35-59","N"),
    ("二區","60-63","Y"),("二區","65-68","N"),("二區","71-75","N"),("二區","76-79","N"),
    ("二區","80-83","N"),("二區","85-89","N"),("二區","85-88","N"),
    ("排除","31-33","N"),("排除","37-39","N"),("排除","37","N"),("排除","50-52","N"),("排除","53-56","N"),
    ("勤務","收水","N"),("勤務","對帳","N"),("勤務","文書","N"),("勤務","查帳","N"),("勤務","W103","N"),
]
DEF_SHIFTS = ["N","11-7","2-10","3'-12","1'-10","12-8","EP1",
              "副值","收水","對帳","文書","查帳","W103","1線","2線","3線","4線","8-5'","8-4'","1-9"]
README = """透析印藥水排班 — 設定檔說明(都可以用 Excel 打開編輯,改完存檔即可)
=====================================================================
1) 組員名單.csv      欄位:卡號, 姓名
   • 增減組員:直接加一列 / 刪一列。卡號不確定可只填姓名,程式會用姓名找。
   • 卡號轉正職變號了沒關係,程式會用姓名自動抓到並提醒你更新。

2) 床號分區.csv      欄位:區域類型, 床號, 盡量避開
   • 區域類型填「一區」「二區」…要開【第三洗腎室】就新增幾列「三區」+ 它的床號,
     程式會自動多排一個三區,不用改程式。
   • 病房/ICU 等不印的床號填「排除」;非床邊勤務填「勤務」。
   • 「盡量避開」填 Y 的床號(例如 22-23/29-30/60-63),程式會盡量不排他印,除非那天排不出別人。
   • 床號要跟班表上「責任區域」欄寫的『一字不差』(例如 1-3,21 / 22-23)。

3) 不可印班別.csv    欄位:班別
   • 這些班別的人當天不能印(大夜 N、11-7、2-10'、3'-12、1'-10、副值…)。要加就加一列。

4) 休診日.csv        欄位:日期, 說明
   • 過年/國定假日/颱風等「沒有透析」的日子,填進來(日期格式 2026-06-15),
     程式排班會自動跳過那天、提前印的天數也會自動順延略過。

5) 排班紀錄.csv      程式自動維護(記每週誰印誰休,用來算長期公平),不用手動改。
"""

# ===================== 小工具:安全建立 / 讀取 CSV =====================
def _write_csv(path, header, rows):
    with open(path,"w",newline="",encoding="utf-8-sig") as f:
        w=csv.writer(f); w.writerow(header)
        for r in rows: w.writerow(r)

def ensure_configs():
    if not os.path.exists(F_ROSTER):
        _write_csv(F_ROSTER, ["卡號","姓名"], DEF_ROSTER)
        warn(f"※ 已建立預設【組員名單】:{F_ROSTER}")
    if not os.path.exists(F_BEDS):
        _write_csv(F_BEDS, ["區域類型","床號","盡量避開"], DEF_BEDS)
        warn(f"※ 已建立預設【床號分區】:{F_BEDS}")
    if not os.path.exists(F_SHIFTS):
        _write_csv(F_SHIFTS, ["班別"], [[s] for s in DEF_SHIFTS])
        warn(f"※ 已建立預設【不可印班別】:{F_SHIFTS}")
    if not os.path.exists(F_HOLIDAY):
        _write_csv(F_HOLIDAY, ["日期","說明"], [])
        warn(f"※ 已建立空的【休診日】:{F_HOLIDAY}(過年/國定假日可填這裡)")
    if not os.path.exists(F_README):
        with open(F_README,"w",encoding="utf-8") as f: f.write(README)

def _read_rows(path):
    if not os.path.exists(path):
        return []
    try:
        with open(path, encoding="utf-8-sig") as f:
            return list(csv.DictReader(f))
    except Exception as e:
        warn(f"⚠ 讀取 {os.path.basename(path)} 失敗({e}),改用預設值"); return []

# ===================== 載入設定 =====================
def load_beds():
    rows=_read_rows(F_BEDS); zone2area={}; avoid=set(); order=[]
    for r in rows:
        area=(r.get("區域類型") or "").strip(); bed=(r.get("床號") or "").strip()
        if not area or not bed: continue
        zone2area[bed]=area
        if (r.get("盡量避開") or "").strip().upper()=="Y": avoid.add(bed)
        if area not in ("排除","勤務") and area not in order: order.append(area)
    if not zone2area:    # 壞檔保底
        for a,b,av in DEF_BEDS:
            zone2area[b]=a
            if av=="Y": avoid.add(b)
            if a not in ("排除","勤務") and a not in order: order.append(a)
    return zone2area, avoid, order

def load_shifts():
    rows=_read_rows(F_SHIFTS); lst=[(r.get("班別") or "").strip() for r in rows]
    lst=[s for s in lst if s]
    return lst or list(DEF_SHIFTS)

def _norm_shift_(s):
    """v3.57（真實事件：余怜緣下週大夜被排進印藥水候選人）：班表 Excel 的「班別」欄
    若用中文輸入法手滑打成全形字母（例如全形「Ｎ」而不是半形「N」），is_excluded_shift()
    原本只對 len(tok)>=3 的代碼做模糊比對，單一字母代碼（大夜固定代碼就是「N」，
    長度=1）完全只接受「一模一樣」的字串比對——全形Ｎ跟半形N在螢幕上長得一模一樣，
    但字元編碼完全不同，`"Ｎ"=="N"` 是 False，比對失敗，大夜被當成正常班別放行。
    用 NFKC 正規化把全形字母/數字轉回半形再比對（ASCII半形字元正規化後不變，不影響
    任何既有行為），一次補掉「全形/半形長得一樣但比不中」這整類輸入錯字，不只修
    這次的「N」。"""
    return unicodedata.normalize("NFKC", (s or "").strip())

def load_force_print():
    """讀取「強制可印.csv」，欄位:姓名（或卡號），回傳 set。"""
    if not os.path.exists(F_FORCE): return set()
    rows=_read_rows(F_FORCE); out=set()
    for r in rows:
        v=(r.get("姓名") or r.get("卡號") or "").strip()
        if v: out.add(v)
    return out

def load_holidays():
    rows=_read_rows(F_HOLIDAY); hs=set()
    for r in rows:
        s=(r.get("日期") or "").strip()
        if not s: continue
        try: hs.add(datetime.strptime(s[:10], "%Y-%m-%d").date())
        except Exception: warn(f"⚠ 休診日『{s}』格式不對(要 2026-06-15 這種),已略過")
    return hs

def load_roster():
    rows=_read_rows(F_ROSTER); seen=set(); roster=[]
    for r in rows:
        c=(r.get("卡號") or "").strip(); n=(r.get("姓名") or "").strip()
        if not c and not n: continue
        key=(c,n)
        if key in seen: warn(f"⚠ 名單有重複:{n}({c}),只算一次"); continue
        seen.add(key); roster.append({"card":c,"name":n})
    if not roster: warn("❌ 組員名單是空的!請在 組員名單.csv 填入組員")
    return roster

def save_roster(roster):
    _write_csv(F_ROSTER, ["卡號","姓名"], [(m["card"],m["name"]) for m in roster])

# ===================== 全域設定容器 =====================
ZONE2AREA={}; AVOID=set(); PRINT_AREAS=[]; SHIFT_EXCLUDE=[]; HOLIDAYS=set()
FORCE_PRINT=set()   # 本週強制可印人員（放假仍可印），存姓名或卡號
UNKNOWN_BEDS={}     # 床號字串 -> set((姓名,日期))

def _shift_tok_in(tok, s):
    """v3.50（獨立稽查低-19）：不可印班別表裡有「1-9」「2-10」這種純數字-連字號代碼，
    原本用 `tok in s` 純子字串比對，會被夾在別的數字班別碼裡誤配——例如某人班別若是
    「11-9」（1加1小時的11-9班），字串裡確實含有子字串「1-9」，就會被誤判成不可印班別
    整個排除掉，其實那是完全不同的一個班。改成：token 開頭/結尾是數字時，前後不能
    緊接著別的數字（用 lookaround 卡住），這樣「1-9」只會配到真的獨立出現的「1-9」，
    不會誤配到「11-9」或「1-90」這種前後還有數字接著的情況；token 不是以數字開頭/
    結尾的（例如中文班別名稱）維持原本行為不變。"""
    pat = re.escape(tok)
    if tok[:1].isdigit(): pat = r'(?<!\d)' + pat
    if tok[-1:].isdigit(): pat = pat + r'(?!\d)'
    return re.search(pat, s) is not None

def is_excluded_shift(s):
    s=_norm_shift_(s)
    if not s: return False
    for tok in SHIFT_EXCLUDE:
        tok=_norm_shift_(tok)
        if s==tok: return True
        if len(tok)>=3 and _shift_tok_in(tok, s): return True
    return False

def zone_area(zone):
    z=(zone or "").strip()
    if z=="": return "空"
    return ZONE2AREA.get(z, "未知")

# ===================== 治療日工具(跳過週日 + 休診日) =====================
def is_treat_day(d): return d.weekday()!=6 and d not in HOLIDAYS
def step(d, fwd):
    for _ in range(20):
        d = d + timedelta(days=1) if fwd else d - timedelta(days=1)
        if is_treat_day(d): return d
    return None
def prev_treat(d): return step(d, False)
def next_treat(d): return step(d, True)

# ===================== 解析「目標分頁」→ 每人每日期狀態 =====================
def _cell(df,r,c):
    if r<0 or r>=len(df) or c<0 or c>=df.shape[1]: return ""
    v=df.iat[r,c]; return "" if pd.isna(v) else str(v).strip()

# 抓不到日期時的診斷資訊（由 parse_sheet 填，主程式在報錯時拿來給使用者看）
PARSE_DIAG = {}

def date_fail_hint():
    """把「為什麼抓不到日期」講清楚，不要只丟一句『抓不到日期』讓人乾瞪眼。"""
    d = PARSE_DIAG
    if not d:
        return "（沒有取得診斷資訊）"
    if d.get("n_blocks", 0) == 0:
        return (f"表頭在第 {d.get('header_row')} 列（有找到『卡號/姓名』），但整列找不到任何『類別』欄位。"
                "→ 這通常表示班表格式跟以往不同，或這個分頁還是空白樣板。")
    return (f"表頭在第 {d.get('header_row')} 列，找到 {d.get('n_blocks')} 個『類別』欄位，"
            f"但只有 {d.get('n_dates')} 個上方讀得到日期。實際讀到的內容："
            + "；".join(d.get("samples", []))
            + "\n   → 最常見的兩個原因：①這週班表還沒填（醫院只先開了空表）"
              "②日期欄位格式跟以往不同。請把這個 .xls 檔給 AI 看，一次就能確認。")

def parse_date(v):
    if v is None: return None
    if isinstance(v,(pd.Timestamp,datetime)):
        try: return v.date()
        except Exception: return None
    s=str(v).strip()
    import re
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


def parse_sheet(path, sheet):
    df=pd.read_excel(path,sheet_name=sheet,header=None)
    hr=None
    for i in range(len(df)):
        if _cell(df,i,0)=="卡號" and _cell(df,i,1)=="姓名": hr=i; break
    if hr is None: raise RuntimeError(f"分頁「{sheet}」找不到『卡號/姓名』表頭,請確認檔案格式")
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
    _h1, _h2, _hsrc = week_hint(path, sheet)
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
    # 第五輪（v3.51，2026-08-10真實事件）：整份檔案的日期格全部完整合法（例如
    # 「2026/07/27」），前面四層完全不會被觸發（第一層就直接成功）——但這份檔案
    # 根本是另外兩週前的舊資料，檔名/分頁名寫「115.08.10~115.08.16」，表格裡卻是
    # 「2026/07/27~2026/08/02」。這種「內容看起來合法、但整份對到別週去了」的情況，
    # 過去完全沒有任何檢查，全靠玉繡肉眼比對格子內容才發現，屬於僥倖。
    # 這裡不管前面哪一層解出日期，只要有解出任何一個真實日期、且檔名/分頁名也能
    # 給出參考日期，就比對兩者差距——差超過3天（正常同一週的第一欄跟檔名起始日
    # 最多差1~2天，例如班表偶爾從週二才開始），視為極可能給錯檔案。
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
    # 第六輪（v3.58，2026-12-06真實事件：余怜緣下週大夜被排進印藥水候選人）：第五輪
    # 只檢查「整份檔案的日期範圍」合不合理，這次真正出包的是檔案內部——7個『類別』
    # 欄位理論上該對應一週7個不同的日子，但其中一欄的日期格被複製貼上成跟另一欄
    # 一模一樣（例如週五那欄的日期打成跟週三同一天），兩欄範圍起訖完全正常、第五輪
    # 完全不會觸發。下面 status.setdefault(card,{})[d]=... 是用「日期」當 key，兩個
    # 欄位解出同一個日期時，後面處理的那欄會**直接覆蓋**前面那欄的班別資料（整欄
    # 的大夜/副值都可能被洗成別天的白班資料），而且不會有任何錯誤或例外——完全
    # 靜默，排出來的人數、格式看起來一切正常，只有被覆蓋的那個人會被誤判成別的
    # 班別。這裡在覆蓋真的發生之前，先比對 bdates 裡有沒有重複日期，抓到了就大聲
    # 擋下來，不要讓它默默洗掉資料。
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
    PARSE_DIAG.clear()
    PARSE_DIAG.update({"header_row": hr+1, "n_blocks": len(blocks),
                       "n_dates": sum(1 for d in bdates if d), "samples": _diag})
    status={}; name_of={}; by_name={}
    for r in range(hr+1,len(df)):
        card=_cell(df,r,0); name=_cell(df,r,1)
        if not card and not name: continue
        if card and name: name_of[card]=name
        if name and card: by_name.setdefault(name,card)
        if not card: continue
        for c,d in zip(blocks,bdates):
            if d is None: continue
            status.setdefault(card,{})[d]=(_cell(df,r,c),_cell(df,r,c+1),_cell(df,r,c+2))
    monday=bdates[0] if bdates and bdates[0] else None
    return status, name_of, by_name, monday

# ===================== 比對名單(卡號優先 / 姓名補位 / 變號自動更新) =====================
def match_members(roster, status, name_of, by_name):
    members=[]
    for m in roster:
        card,name=m["card"],m["name"]
        if card and card in status:
            members.append({"card":card,"name":name or name_of.get(card,name)})
        elif name and name in by_name:
            nc=by_name[name]
            # v3.50（獨立稽查低-17）：這裡原本講「已自動更新名單檔」，但兩個原因讓這句話
            # 是假的：①透過 app.py 網頁執行時，save_roster() 寫的是 run_tool() 開的
            # tempdir 裡那份 組員名單.csv，一執行完 shutil.rmtree 就整個被丟掉，根本沒有
            # 「存到」任何使用者看得到的地方；②就算真的存到本機，本機 CSV 現在只是雲端
            # 讀不到時的備援保底（見 get_roster_full()），雲端「組員名單」分頁才是真正
            # 的單一來源——本機存了雲端也不會跟著動，下次照樣要重新對一次。改成明確
            # 提醒使用者去雲端「👥 組員名單」分頁自己改，不再宣稱系統已經處理好了。
            warn(f"⚠ 「{name}」卡號變了:名單 {card or '(空)'} → 班表 {nc};本次排班先照新卡號處理，"
                 f"但請記得去雲端「👥 組員名單」分頁把「{name}」的卡號也改成 {nc}，否則下次還是要重對一次")
            m["card"]=nc
            members.append({"card":nc,"name":name})
        else:
            warn(f"❌ 名單上的「{name}({card})」這週班表找不到 → 請確認:離職/換人/整週休假?(本週略過)")
    # v3.50（低-17）：這次排班用新卡號臨時頂著只影響 m（roster 這份 in-memory 資料，
    # 只在這次執行期間有效），不再呼叫 save_roster() 假裝存檔——見上方註解，那份存檔
    # 在 app.py 的 tempdir 裡存了也是白存，雲端才是真正的單一來源。
    return members

# 某人某天 →('白'/'夜', 區域);不可印回 (None,None)
# 強制可印（FORCE_PRINT）只影響排序優先權，不改變這裡的資格判斷
def kind_area(status, card, d, name=""):
    if d is None: return (None,None)
    rec=status.get(card,{}).get(d)
    if not rec: return (None,None)          # 班表空白（放假不在院）→ 不能印
    cat,shift,zone=rec; s=shift.strip()
    if is_excluded_shift(s): return (None,None)   # 大夜/副值等排除班別 → 不能印
    a=zone_area(zone)
    if a=="未知" and zone.strip():
        UNKNOWN_BEDS.setdefault(zone.strip(),set()).add((name,d)); return (None,None)
    if a in PRINT_AREAS:
        if s.startswith("D"): return ("白",a)
        if s.startswith("E"): return ("夜",a)
    return (None,None)

# ===================== 公平:歷史累計 =====================
def load_history(skip_week=None):
    cnt={}; rest={}
    for r in _read_rows(F_HISTORY):
        if r.get("週次")==skip_week: continue
        c=r.get("卡號"); st=r.get("狀態")
        if st=="印": cnt[c]=cnt.get(c,0)+1
        elif st=="休": rest[c]=rest.get(c,0)+1
    return cnt, rest

# ===================== 核心排班(以治療日為軸,區域數一般化) =====================
def assign(members, status, window, hist_cnt, hist_rest=None):
    if hist_rest is None: hist_rest = {}
    idx={m["card"]:i for i,m in enumerate(members)}
    # 公平排序：印次數 - 休息次數，負值越大（休越多）越優先印
    cost={m["card"]: hist_cnt.get(m["card"],0) - hist_rest.get(m["card"],0) for m in members}
    p1={T:prev_treat(T) for T in window}
    p2={T:prev_treat(p1[T]) if p1[T] else None for T in window}
    # 強制可印：玉繡手動指定的人，優先於公平排序（卡號或姓名）
    # v3.41：改成也接受「只打名不打姓」的簡稱（例：怡璇 → 黃怡璇）。舊版只做精確比對，
    # 但 UI 輸入框的 placeholder 範例寫的正是「怡璇 / 冠秀」這種簡稱，永遠比不中，
    # 而且畫面還是會顯示「ℹ 強制可印人員：怡璇」看起來像有生效——靜默失效最危險。
    def is_force(c):
        if c in FORCE_PRINT: return True
        nm = name_of_g.get(c, "")
        if not nm: return False
        if nm in FORCE_PRINT: return True
        # 簡稱比對：輸入「怡璇」要能對到「黃怡璇」（長度≥2 才比，避免單字誤傷）
        return any(len(f) >= 2 and nm.endswith(f) for f in FORCE_PRINT)

    def cands(T, areas):
        res={}
        for m in members:
            c=m["card"]; nm=m["name"]
            k1,a1=kind_area(status,c,p1[T],nm)
            if k1=="白" and a1 in areas:
                z=status[c][p1[T]][2]; res[c]=("白",p1[T],a1,z, z.strip() in AVOID)
            k2,a2=kind_area(status,c,p2[T],nm)
            if k2=="夜" and a2 in areas and c not in res:
                z=status[c][p2[T]][2]; res[c]=("夜",p2[T],a2,z, z.strip() in AVOID)
        return res

    slots=[(T,A) for T in window for A in PRINT_AREAS]
    same={(T,A):cands(T,{A}) for (T,A) in slots}
    others={A:[x for x in PRINT_AREAS if x!=A] for A in PRINT_AREAS}
    cross={(T,A):cands(T,set(others[A])) for (T,A) in slots}

    assign_slot={}; slot_info={}; member_days={}
    area_avail={(T,A):len(same[(T,A)]) for (T,A) in slots}
    def used_day(c,T): return T in member_days.get(c,[])
    def order_same(pool):
        # 強制可印最優先，其次公平排序
        return sorted(pool, key=lambda c:(0 if is_force(c) else 1, pool[c][4], cost[c], len(member_days.get(c,[])), idx[c]))
    def order_cross(pool, T):
        return sorted(pool, key=lambda c:(0 if is_force(c) else 1, -area_avail.get((T,pool[c][2]),0), pool[c][4],
                                          cost[c], len(member_days.get(c,[])), idx[c]))

    # 回合1+2 合併:全域最佳化配對(同區+跨區一起解，取代舊版「先貪心用光同區、剩的才給跨區」)
    # 原本 Round1 用貪心逐格搶人，換個處理順序就會搶錯人、逼別人印第二次(v3.31 bug)。
    # 改用整體最佳指派(scipy linear_sum_assignment)：把「同區」「跨區」候選人一起放進同一個
    # 配對問題解，直接算出「本回合能填滿最多格子、且雙印人數最少」的那組解，不受格子處理順序影響。
    # 優先序不變：強制可印 > 同區優先於跨區 > 盡量避開床 > 公平cost > 名單順序。
    import numpy as _np
    from scipy.optimize import linear_sum_assignment as _lsa
    _people=[m["card"] for m in members]; _pidx={c:i for i,c in enumerate(_people)}
    _BIG=10**13   # 遠大於任何合法組合的總分，確保「填滿格子」永遠優先於「排序偏好」
    _mat=_np.full((len(slots), len(_people)), _BIG, dtype=_np.int64)
    _iscross={}
    for _si,(T,A) in enumerate(slots):
        for c,info in same[(T,A)].items():
            _av=info[4]
            _rank=(0)*10**10 + (0 if is_force(c) else 1)*10**8 + (1 if _av else 0)*10**6 + (cost[c]+1000)*100 + idx[c]
            if _rank < _mat[_si,_pidx[c]]:
                _mat[_si,_pidx[c]]=_rank; _iscross[(_si,_pidx[c])]=False
        for c,info in cross[(T,A)].items():
            _av=info[4]
            _rank=(1)*10**10 + (0 if is_force(c) else 1)*10**8 + (1 if _av else 0)*10**6 + (cost[c]+1000)*100 + idx[c]
            if _rank < _mat[_si,_pidx[c]]:
                _mat[_si,_pidx[c]]=_rank; _iscross[(_si,_pidx[c])]=True
    _rows,_cols=_lsa(_mat)
    for _si,_pi in zip(_rows,_cols):
        if _mat[_si,_pi] >= _BIG: continue   # 這格真的沒有合法候選人，留給回合3
        T,A=slots[_si]; c=_people[_pi]
        _isc=_iscross[(_si,_pi)]
        pool = cross[(T,A)] if _isc else same[(T,A)]
        kind,src,za,z,av=pool[c]
        assign_slot[(T,A)]=c; member_days.setdefault(c,[]).append(T)
        slot_info[(T,A)]=(kind,src,_isc,av)
        if _isc:
            warn(f"※ {lab(T)} {A} 沒有本區的人 → 從「{za}」借「{name_of_g.get(c,c)}」過來印")
    # 回合3:還是空 → 某人印第二次(跨區優先於同區；盡量間隔久；同日一+二也允許)
    # 鐵律：有任何跨區候選人可印第二次時，絕不先動同區候選人印第二次
    for (T,A) in slots:
        if (T,A) in assign_slot: continue
        merged=dict(cross[(T,A)]); merged.update(same[(T,A)])
        def gap(c):
            ds=member_days.get(c,[]); return min((abs((T-d).days) for d in ds), default=99)
        cand=[c for c in merged if len(member_days.get(c,[]))<2]
        cand.sort(key=lambda c:(0 if is_force(c) else 1,  # 強制可印最優先
                                merged[c][4],
                                0 if c not in same[(T,A)] else 1,  # 跨區(0)優先於同區(1)
                                -gap(c), cost[c], idx[c]))
        if cand:
            c=cand[0]; g=gap(c); kind,src,za,z,av=merged[c]; isc=(c not in same[(T,A)])
            assign_slot[(T,A)]=c; member_days.setdefault(c,[]).append(T)
            slot_info[(T,A)]=(kind,src,isc,av)
            note="(同日一+二)" if g==0 else ""
            cross_note="跨區" if isc else "同區"
            warn(f"※ {lab(T)} {A} 人手不足 → 安排「{name_of_g.get(c,c)}」{cross_note}印第二次{note}(替代方案)")
    # 仍排不出
    for (T,A) in slots:
        if (T,A) not in assign_slot:
            warn(f"❌ {lab(T)} {A} 完全排不出人!請手動處理(名單上會留白標 ❌)")

    able=set()
    for s in slots: able|=set(same[s].keys())
    return slots, assign_slot, slot_info, member_days, able

WD=["週一","週二","週三","週四","週五","週六","週日"]
def lab(d): return f"{WD[d.weekday()]}{d.month}/{d.day}"
name_of_g={}

# ===================== 主流程 =====================
def run():
    path  = sys.argv[1] if len(sys.argv)>1 else None
    sheet = sys.argv[2] if len(sys.argv)>2 else None
    if not path or not os.path.exists(path):
        print("用法:python 排班.py <班表.xls> [分頁名稱]");
        print("（分頁不填=自動用最後一個分頁／最新一週）"); return

    ensure_configs()
    global ZONE2AREA, AVOID, PRINT_AREAS, SHIFT_EXCLUDE, HOLIDAYS, FORCE_PRINT, name_of_g
    ZONE2AREA, AVOID, PRINT_AREAS = load_beds()
    SHIFT_EXCLUDE = load_shifts(); HOLIDAYS = load_holidays()
    FORCE_PRINT = load_force_print()
    if FORCE_PRINT:
        warn("ℹ 強制可印人員（放假仍排入候選）：" + "、".join(sorted(FORCE_PRINT)))
        # v3.41：對不到人的輸入要吵出來，不要靜默失效還顯示得像有生效
        _roster_all = load_roster()
        _valid = set()
        for _m in _roster_all:
            _nm, _cd = _m.get("name",""), _m.get("card","")
            for _f in FORCE_PRINT:
                if _f == _cd or _f == _nm or (len(_f) >= 2 and _nm.endswith(_f)):
                    _valid.add(_f)
        _bad = sorted(FORCE_PRINT - _valid)
        if _bad:
            warn("⚠ 強制可印『" + "、".join(_bad) + "』在組員名單裡找不到對應的人，這幾筆沒有生效！"
                 "（請確認姓名有沒有打錯，卡號或全名最保險）")
    if not PRINT_AREAS:
        print("❌ 床號分區.csv 裡沒有任何『可印區域』,請檢查設定檔"); return

    try:
        xls=pd.ExcelFile(path)
    except Exception as e:
        print(f"❌ 打不開班表檔:{e}"); return
    if sheet is None:
        sheet=xls.sheet_names[-1]
        for _sn in reversed(xls.sheet_names):
            try:
                _df=pd.read_excel(path,sheet_name=_sn,header=None)
                if any((_cell(_df,_i,0)=='卡號' and _cell(_df,_i,1)=='姓名') for _i in range(len(_df))):
                    sheet=_sn; break
            except Exception: pass
    if sheet not in xls.sheet_names:
        print(f"❌ 找不到分頁「{sheet}」。可用分頁:{xls.sheet_names}"); return

    status, name_of, by_name, monday = parse_sheet(path, sheet)
    name_of_g=name_of
    if not monday:
        print(f"❌ 分頁「{sheet}」抓不到日期,無法決定治療日")
        print("   " + date_fail_hint())
        return

    window=[]; t=next_treat(monday)
    for _ in range(6):
        if t is None: break
        window.append(t); t=next_treat(t)
    # v3.50（獨立稽查低-15）：next_treat 連續跳休診日跳到超出搜尋範圍（例如遇到
    # 罕見的長假期串連，如農曆年+補假湊在一起）時，window 會整個是空的。原本沒擋，
    # 後面 window[0]／window[-1] 會直接 IndexError，使用者只會看到一串 traceback、
    # 完全不知道發生什麼事。改成明確擋下來、印出可理解的錯誤訊息再 return。
    if not window:
        print("❌ 這一週從頭到尾都判定為休診日，抓不到任何治療日，無法排藥水名單")
        print("   請確認休診日設定是否誤把整週都標成休診（雲端「休診日」分頁 / 本機 休診日.csv）")
        return
    skipped=[d for d in (monday+timedelta(days=i) for i in range(1,8)) if d in HOLIDAYS]
    if skipped: warn("ℹ 視為休診跳過:" + "、".join(lab(d) for d in skipped))

    roster=load_roster()
    members=match_members(roster, status, name_of, by_name)
    name_of_g={**name_of, **{mm["card"]:mm["name"] for mm in members}}
    hist_cnt, hist_rest = load_history(skip_week=sheet)
    slots, assign_slot, slot_info, member_days, able = assign(members, status, window, hist_cnt, hist_rest)
    nm=lambda c: ({m["card"]:m["name"] for m in members}).get(c) or name_of.get(c,c)

    allcards=[m["card"] for m in members]
    printed=set(member_days.keys())
    notprinted=[c for c in allcards if c not in printed]
    forced=[c for c in notprinted if c not in able]

    # ---------- 螢幕 ----------
    print(f"\n■ 檔案:{os.path.basename(path)}　分頁:{sheet}")
    print(f"■ 可印區域:{'、'.join(PRINT_AREAS)}　名單治療日:{lab(window[0])} ~ {lab(window[-1])}")
    print(f"■ 規則:白班印前1治療日、小夜印前2治療日(自動跳週日/連假)\n")
    print("="*16+f" 下週印藥水名單(按治療日) "+"="*16)
    print(f'{"":6}'+"".join(f'{lab(T):<15}' for T in window))
    for A in PRINT_AREAS:
        line=f'{A:<6}'
        for T in window:
            c=assign_slot.get((T,A))
            if not c: line+=f'{"❌排不出":<15}'; continue
            kind,src,isc,av=slot_info[(T,A)]
            tag=f"({src.month}/{src.day}印)"
            if isc: tag+="🔺"
            if len(member_days.get(c,[]))>=2: tag+="雙"
            line+=f'{nm(c)+tag:<15}'
        print(line)
    print("-"*64)
    print("本週休息(都算進公平輪序):", "、".join(nm(c) for c in notprinted) or "無")
    if forced:
        print("  ↳ 其中因病房/ICU/大夜/休假當週不能印:", "、".join(nm(c) for c in forced))

    print("\n【公平累計】(含本週;休=沒印的週數,病房/休假也算)")
    nc=dict(hist_cnt); nr=dict(hist_rest)
    for c in printed:    nc[c]=nc.get(c,0)+1
    for c in notprinted: nr[c]=nr.get(c,0)+1
    for m in sorted(members, key=lambda m:nc.get(m["card"],0)):
        c=m["card"]; mk="印" if c in printed else "休"
        print(f'  {m["name"]:<5} 印{nc.get(c,0):>2} 休{nr.get(c,0):>2}  本週:{mk}')

    if UNKNOWN_BEDS:
        print("\n【⚠ 未知床號(沒在 床號分區.csv 裡,已當不可印,請補設定)】")
        for z,who in UNKNOWN_BEDS.items():
            ppl="、".join(sorted({f"{n}" for n,_ in who if n}))
            print(f"  床號「{z}」  出現於:{ppl}")
    if WARN:
        print("\n【提醒/警告】")
        for w in WARN: print("  "+w)

    # ---------- 輸出 Excel + 文字 ----------
    def celltext(T,A):
        c=assign_slot.get((T,A))
        if not c: return "❌排不出"
        kind,src,isc,av=slot_info[(T,A)]
        t=nm(c)+f"({src.month}/{src.day}印)"
        if isc: t+="🔺"
        if len(member_days.get(c,[]))>=2: t+="雙印"
        return t
    cols={lab(T):[celltext(T,A) for A in PRINT_AREAS] for T in window}
    out_x=os.path.join(OUT_DIR,f"印藥水名單_{sheet}.xlsx")
    try:
        pd.DataFrame(cols, index=PRINT_AREAS).to_excel(out_x)
        _color_excel(out_x, cols)
        print(f"\n✔ Excel:{out_x}")
    except Exception as e:
        warn(f"⚠ 寫 Excel 失敗:{e}")

    lines=[f"📋 下週印藥水名單(治療日 {lab(window[0])}~{lab(window[-1])})",""]
    for T in window:
        parts=[]
        for A in PRINT_AREAS:
            c=assign_slot.get((T,A)); parts.append(f"{A}:{nm(c) if c else '❌排不出'}")
        lines.append(f"{lab(T)}　"+"　".join(parts))
    lines+=["","休息:"+("、".join(nm(c) for c in notprinted) or "無")]
    out_t=os.path.join(OUT_DIR,f"印藥水名單_{sheet}.txt")
    try:
        with open(out_t,"w",encoding="utf-8") as f: f.write("\n".join(lines))
        print(f"✔ 文字(可貼LINE):{out_t}")
    except Exception as e:
        warn(f"⚠ 寫文字檔失敗:{e}")

    # ---------- 雲端貼上版(印日期,區,姓名) ----------
    out_c=os.path.join(OUT_DIR,f"雲端貼上_{sheet}.csv")
    try:
        with open(out_c,"w",newline="",encoding="utf-8-sig") as f:
            w=csv.writer(f); w.writerow(["印日期","區","姓名"])
            for T in window:
                for A in PRINT_AREAS:
                    c=assign_slot.get((T,A))
                    if not c: continue
                    src=slot_info[(T,A)][1]
                    w.writerow([f"{src.year}-{src.month:02d}-{src.day:02d}", A, nm(c)])
        print(f"✔ 雲端貼上版：{out_c}")
    except Exception as e:
        warn(f"⚠ 寫雲端貼上版失敗：{e}")

    # ---------- 寫回歷史(同一週覆蓋,不重複累計) ----------
    rows=[r for r in _read_rows(F_HISTORY) if r.get("週次")!=sheet]
    for m in members:
        c=m["card"]; st="印" if c in printed else "休"
        days=";".join(lab(T) for T in member_days.get(c,[]))
        rows.append({"週次":sheet,"卡號":c,"姓名":m["name"],"狀態":st,"治療日":days})
    try:
        with open(F_HISTORY,"w",newline="",encoding="utf-8-sig") as f:
            w=csv.DictWriter(f,fieldnames=["週次","卡號","姓名","狀態","治療日"]); w.writeheader()
            for r in rows: w.writerow(r)
    except Exception as e:
        print(f"⚠ 寫排班紀錄失敗(不影響本次名單):{e}")

def _color_excel(path, cols):
    """把『排不出』標紅、跨區/雙印標橙。失敗就算了,不影響名單。"""
    try:
        from openpyxl import load_workbook
        from openpyxl.styles import PatternFill
        red=PatternFill("solid",fgColor="FFC7CE"); orange=PatternFill("solid",fgColor="FFE5B4")
        wb=load_workbook(path); ws=wb.active
        for row in ws.iter_rows(min_row=2, min_col=2):
            for cell in row:
                v=str(cell.value or "")
                if "排不出" in v: cell.fill=red
                elif "🔺" in v or "雙印" in v: cell.fill=orange
        wb.save(path)
    except Exception:
        pass

def main():
    try:
        run()
    except Exception as e:
        print("\n❌ 程式遇到沒預期到的狀況,但我幫你攔下來了(不會弄壞檔案)。")
        print("   錯誤訊息:", e)
        print("   detail：")
        traceback.print_exc()

if __name__=="__main__":
    main()
