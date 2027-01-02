/**
 * 透析印藥水 LINE 小幫手 v6.7 — Apps Script
 * ════════════════════════════════════════════════════════
 *  v6.7（2027-01-02，使用者實際回報）：v6.6加了星期幾之後，使用者接著指出提醒訊息
 *   只看得出「印日期」，看不出這批藥水是給哪一天治療用的（白班提前1天印、小夜
 *   提前2天印，印日期≠治療日），常常看到訊息會忘記是給明天還是後天治療用的。
 *   這個資訊其實 `排班.py` 早就算好了（`lab(T)` 產生的「週X M/D」標籤），只是
 *   app.py 送資料到雲端時只送「印日期/區/姓名」3欄，把治療日這欄（當時標成
 *   「多餘的治療欄」）擋在半路沒送出去。改法：
 *   ① app.py `setWeek` 的 payload 多送第4欄「治療日」
 *   ② `.gs` 的「本週名單」分頁schema從3欄擴成4欄（`ensureSheet_`/
 *     `writeAllRowsFast_` 都同步改），`sendReminders()` 用表頭比對讀出這欄
 *     （讀不到就整段省略，不會讓舊格式資料報錯——整份全新資料格式change不是
 *     累加式migration，`writeAllRowsFast_`本來就是每次整份清空重寫，不用擔心
 *     新舊欄位並存的問題）
 *   ③ 訊息格式從「要印「一區」藥水喔」改成「要印「一區」M/d(週X)的藥水喔」，
 *     治療日一樣套用跟印日期同款的「M/d(週X)」樣式，讀起來一致
 *   用 node vm 載入真實原始碼執行驗證：①白班/小夜兩種情境訊息都正確同時顯示
 *   印日期跟治療日 ②刻意測試「本週名單」停留在舊的3欄格式（沒有治療日欄）時，
 *   訊息正確退回省略該段的舊寫法、不會拋出任何例外，確認向下相容。
 *   ⚠️ 部署順序：這次同時動到 app.py（Streamlit，push就自動上線）跟 .gs（手動
 *   部署）——**務必先部署.gs新版，再讓app.py新版上線**，順序顛倒的話，app.py
 *   送出4欄資料、.gs舊版schema還停在3欄，`writeAllRowsFast_`的欄數保護機制會
 *   直接拋例外，整個「送到雲端」會失敗（不是只差治療日沒顯示，是會整個壞掉）。
 *  v6.6（2026-12-25，使用者實際回報）：印藥水提醒訊息「要印一區的藥水」太簡潔，
 *   希望講清楚是幾月幾號、星期幾，不是只看日期還要自己換算星期幾。純文字呈現
 *   改動，不影響任何判斷/排除邏輯。新增 `_weekdayCh_(d)`，`sendReminders()` 裡
 *   組訊息用的 `md` 從單純「M/d」改成「M/d(週X)」（例：12/25(週五)）。
 *   用 node vm 載入真實原始碼執行驗證：①`_weekdayCh_` 對7天（週日~週六）逐一
 *   核對正確 ②`sendReminders()` 真的跑一次（含模擬的本週名單/提醒紀錄/對照資料），
 *   擷取實際送出的 LINE 訊息文字，確認真的包含「M/d(週X)」格式，不是只測函式
 *   本身，是連同訊息組裝、發送這條完整路徑一起驗證過。
 *  v6.5（2026-08-10）獨立派出的資安漏洞稽查agent找出的問題，逐項修（不含使用者明講
 *  「太麻煩不修」的Streamlit網頁加密碼那項）：
 *  【高】WRITE_SECRET 舊值「yaoshui2026」曾經被接續包.md文件明文寫出來，跟著公開
 *   repo一起外流——任何人都能繞過網頁，直接對這支.gs的API發完整讀寫請求（改組員
 *   名單、洗掉排班/稽核歷史、觸發LINE通知…全部15個action）。
 *   ⚠️ 這條在同一輪修復裡自己犯過一次同樣的錯：第一次動手時只是把 WRITE_SECRET
 *   換成新的隨機字串、卻還是直接寫死在.gs跟接續包.md裡——這樣做完全沒解決問題，
 *   新密鑰照樣在push的當下重新外流一次。後來改成 LINE_TOKEN／WRITE_SECRET 都從
 *   Apps Script 的「指令碼屬性」(PropertiesService) 讀取，程式碼本身完全不帶密鑰值，
 *   這才是真正的修法。見下方 LINE_TOKEN/WRITE_SECRET 定義處的部署說明。
 *  【中，M1】sendAuditNotice 的 month/position 原本是呼叫端傳什麼就原封不動拼進LINE
 *   訊息內容，密鑰外流的話等於能借工會官方帳號名義發任意文字。新增 _sanitizeMsgField_()
 *   白名單字元+長度上限收斂。
 *  【中，M3】setValues() 寫入的儲存格內容沒有跳脫，開頭是=/+/-/@的字串會被 Google
 *   Sheets當公式執行（例如塞入=IMPORTXML(...)），玉繡打開試算表時就會自動觸發。新增
 *   _escapeFormulaCell_()，writeAllRowsFast_() 跟 LINE webhook 寫入的訊息文字都套用
 *   （webhook那條完全不驗證密鑰、是任何人傳訊息給官方帳號都能觸發的路徑，優先處理）。
 *  【中，M2，已評估，未做完整修復】doPost 的 LINE webhook 分支（body.events）設計上
 *   就在WRITE_SECRET檢查之前、不驗證LINE官方要求的X-Line-Signature簽章。已實測追查
 *   影響範圍：webhook寫入的「userid」分頁從頭到尾沒有被任何其他函式讀取（真正發通知
 *   查的是「對照」分頁，只能人工維護），所以偽造webhook事件*不能*用來冒充/劫持特定
 *   組員的通知——影響僅止於灌垃圾資料到「userid」分頁。完整修法（HMAC簽章驗證）需要
 *   LINE Channel Secret（不同於Channel Access Token的另一組密鑰），這支.gs目前沒有
 *   存這個值，也不是本地能生出來的東西，需要使用者自己去LINE Developers後台取得後
 *   用PropertiesService存起來才能做——本輪先記錄清楚、不做半套的假驗證。
 *  v6.4（2026-08-08）獨立派出稽查agent全面徹查（跟 app.py v3.50 同一輪），這支.gs命中2項：
 *  【低-14】補發模式下「雙印」（同一人一週印兩次、兩個不同印藥水日）只補得到一個日期，
 *   健康檢查還會**每天**重發同一則「XXX(第二個日期)沒收到提醒」給玉繡，造成警報疲勞。
 *   實測重現（section-21/25那次事故：潘冠秀8/10一區、8/13二區，名單8/14才送達）：她
 *   只收到8/10那則、8/13完全沒發也補不回來。成因：sendReminders() 的 bucket 只用姓名
 *   當 key，同一人第二筆會被 `if (!bucket[nm2])` 擋掉。改成 key 用「姓名|印藥水日」
 *   組合鍵，兩個日期各自獨立成一則提醒；同一人同一天印兩區（同一 key）維持原本合併
 *   成一則的行為不變。下游 flush_() 也跟著改用 info.name（不能再直接用迴圈變數，
 *   因為它現在是組合鍵不是姓名），否則 map[name] 查無此人、提醒紀錄姓名欄會寫進
 *   「潘冠秀|2026-08-10」這種壞字串。已用 gasmock.js 重現雙印情境並確認兩則都送達、
 *   提醒紀錄兩列姓名都正確、健康檢查不再誤報。
 *  【低-18／已知限制，本輪僅記錄未修改】sendReminders() 內 tz 寫死 "Asia/Taipei" 字面值
 *   （非 Session.getScriptTimeZone()），Utilities.formatDate() 這幾處因為都明確傳了
 *   tz 參數，行為不受專案時區設定影響；但 `new Date()`／`.getHours()` 這類沒有明確傳
 *   時區的 Date 方法，其行為由 Apps Script 專案本身的時區設定（appsscript.json，這個
 *   repo 沒有存這個檔）決定，本機無法讀取雲端專案實際設定值，也就無法用實測驗證是否
 *   一致——如果專案時區設定被不小心改成非 Asia/Taipei，「今天」的判斷可能跟預期差一天。
 *   建議：偶爾去 Apps Script 編輯器「專案設定」確認時區仍是「(GMT+08:00) 台北」。
 *  v6.3（2026-08-02）修玉繡回報的「暫存失敗」，順帶挖出一顆更嚴重的地雷：
 *  【症狀】按「✅ 產生定案」跳「⚠️ 雲端草稿暫存失敗（網路問題？）」、按「💾 備份草稿」
 *   跳「暫存失敗，請稍後再試」。**不是網路問題。**
 *  【成因1】「排班草稿」分頁表頭只有 4 欄，但 app.py 的 push_week_draft() 送的是 6 欄
 *   （[週次] + [印日期, 區, 姓名, 🔺跨區, 治療欄key]）。Range.setValues() 欄數對不上
 *   直接拋例外 → 每次都失敗。而且 app.py 讀回來時本來就預期有第5欄才能走「零碰撞」
 *   那條路（同一個印藥水日有多人時，不用靠日期猜是哪一格），所以這個功能從加進來
 *   就沒真正生效過，小巫也從來看不到草稿。表頭補成 6 欄（DRAFT_HEADERS）對齊兩端。
 *  【成因2／更嚴重】writeAllRowsFast_() 是「先 clearContents() 再 setValues()」。
 *   setValues() 一失敗，分頁就停在「已清空、新資料沒寫進去」＝**資料整份消失**。
 *   「排班草稿」就是這樣每次被清成空的（已實際重現：寫入前 2 列 → 失敗後 0 列）。
 *   而這個函式同時被 setWeek(本週名單)、setAllScheduleHistory(排班歷史)、setMembers
 *   (組員名單)、writeHistory_ 共用——同一顆踩在排班歷史上就是整年資料歸零，正是這個
 *   專案出事過好幾次的災情類型（接續包第十三、十六節）。改成先把每列正規化成表頭
 *   寬度、欄數超過就丟例外**中止且完全不動原有資料**，全部檢查完才清空寫入。
 *  v6.2（2026-08-01）補完接續包第二十三節剩下的兩個 GAS 待辦：
 *  【#14】pushLine_() 沒檢查 LINE API 回應碼：原本 muteHttpExceptions:true 把回應
 *   整個吞掉、回傳值也沒人看，就算 LINE 回 401(token失效)/403(額度)/400(userId無效)，
 *   程式一樣當成功、照樣寫「提醒紀錄」、照樣算 sent++。這會同時騙過三道防線：
 *   ①同仁其實沒收到 ②提醒紀錄有假紀錄，dedup 之後永遠不會重試 ③v6.0 健康檢查看到
 *   有紀錄就以為沒事、連玉繡都不會被通知。改成檢查 getResponseCode()，只有 2xx 算成功；
 *   sendReminders 發送失敗就**不寫提醒紀錄**（下次執行自動重試、健康檢查也抓得到），
 *   sendAuditNotice 把失敗人數與名字回傳給網頁，健康檢查那則也會在 log 標明有沒有送出去。
 *  【#16】補發（catch-up）文案沿用「今天」用詞：印藥水日已經過去了才補發時，訊息照講
 *   「⚠️ 今天 M/d 就要印」，但那個日期根本不是今天，同仁會看不懂或誤以為排錯。改成
 *   印藥水日已過就講「⚠️ 補發通知：M/d 就要印…（這個日期已經過了），如果還沒印請盡快
 *   處理」。提前提醒那一層維持原文案（那層的印藥水日一定還沒到，本來就沒有這個問題）。
 *  v6.1（2026-08-01）休診日改成「單一來源」：原本休診日有兩份各自維護的清單——
 *  webapp/休診日.csv（排班.py 的 prev_treat() 用，決定印藥水日往前推幾天）跟這支
 *  .gs 裡寫死的 EXTRA_HOLIDAYS 陣列（prevWorkday_() 用，決定 LINE 提醒往前推的
 *  日子）。改一邊不會同步到另一邊，兩邊一旦對不上，就會出現「排班算出來的印藥水日」
 *  跟「LINE 提醒的日期」差一天——跟 v5.8 修掉的 off-by-one 是同一類災情，只是還沒
 *  實際爆發（因為到目前為止兩份清單剛好都是空的）。
 *  改法：試算表新增「休診日」分頁（欄位：日期, 說明）當唯一來源。
 *   • 這支 .gs 的 isWorkday_() 改讀該分頁（getHolidaySet_()，同一次執行只讀一次、
 *     結果快取起來，避免 prevWorkday_ 迴圈重複打 API）
 *   • app.py 新增 getHolidays/setHolidays 兩個 action，排班前把雲端休診日當
 *     config_override 餵給 排班.py／稽核.py，跟組員名單走同一套「雲端優先、
 *     本機 CSV 保底」模式
 *   • EXTRA_HOLIDAYS 從此只是「分頁還不存在時的一次性種子」，不再是維護入口
 *  日期一律經 normDate_() 正規化再比對——Google Sheets 會把「2026-01-01」存成
 *  日期型別，getValues() 拿到的是 Date 物件，直接 String() 會變 "Wed Jan 01 2026…"
 *  永遠比不中（這正是 app.py v3.41 gs_date_to_ymd 修過的同一類型別陷阱）。
 *  v6.0（2026-07-21）加「主動健康檢查」：使用者反映「有些同仁沒收到提醒也不會主動
 *  告知」——光靠v5.9的補發機制還是被動的，如果補發之後還是漏了（例如缺userId對照、
 *  發送當下出錯），沒有人會發現。改成每次sendReminders()執行完，順便掃一次本週名單
 *  裡所有印藥水日「今天或已過」的人，檢查提醒紀錄有沒有他至少一則紀錄，完全沒有的人
 *  直接組清單發LINE通知玉繡本人，變成系統主動抓漏，不用等同仁反映才知道。
 *  v5.9（2026-07-21）加「補發」機制：v5.8修好算錯天之後，發生林欣儀/高翠盈那週完全沒
 *  收到提醒——原因是名單送到雲端的時間(7/19傍晚)晚於她們提醒窗口該發生的日子(7/17~18)，
 *  每天固定一次的排程執行時名單還沒進來，之後也沒有補救機制。就算玉繡照平常週日送出
 *  下週名單，只要有人印藥水日是週一，提前提醒該發的日子是週六，一樣會卡到同樣的縫——
 *  不是「送太晚」的問題，是「每天只固定檢查一次」這個機制本身沒有補漏的能力。
 *  解法：`setWeek` 收到新名單、寫入本週名單的當下，立刻呼叫 sendReminders(true)（補發
 *  模式）——只要有人的提醒窗口「今天或更早」已經到期但還沒發過，馬上補發，不用等隔天
 *  固定排程。原本的每日固定觸發（呼叫 sendReminders()，不帶參數）行為完全不變。
 *  防重複也一併加固：改成掃「提醒紀錄」全部歷史列（不再只看「今天」），因為補發可能
 *  發生在跟「精準當天」不同的日子，只看「今天」會讓dedup在補發後的隔天固定排程失效、
 *  重複發送。
 *  v5.8（2026-07-20）修正提醒日期系統性提早一個工作天的bug：sendReminders() 原本假設
 *  「本週名單」存的日期是「上班日」，還要再往前推一個上班日才是真正印藥水日。但這欄
 *  日期本身就已經是 app.py（排班.py）算好、Streamlit畫面顯示、玉繡實際送出的真正印藥水日，
 *  不需要再往前推。實測0720~0726整週12人全部被提早一個工作天發提醒（不是單一個案），
 *  已拿掉多餘的那一次 prevWorkday_()，改成直接用名單存的日期當印藥水日。
 *  v5.7（2026-07-19）：v5.6 加的 Logger.log 使用者在「執行項目」畫面點不開看不到內容，
 *  改成直接把 ss.getId()/ss.getName()/寫入前後列數/收到的rows筆數/key 塞進回傳的 JSON，
 *  這樣 app.py 收到回應時就能直接把診斷資訊顯示在 Streamlit 畫面上，不必再靠 Apps Script
 *  的記錄檔 UI。Logger.log 保留，當作備援。
 *  功能①：自動收 userId（LINE webhook）
 *  功能②：每天自動發提醒 ★名單日期=印藥水日（v5.8修正，跳過週日/休診日）；提前一則+當天一則；
 *  含防重複；名單送到當下立即補發已逾期未發的提醒（v5.9）；主動健康檢查、發現完全
 *  沒收到提醒的人直接通知玉繡（v6.0）
 *  功能③：接收網頁送來的名單（setWeek）
 *  功能④：儲存/讀取排班歷史（供下週公平輪序）
 *  功能⑤：儲存/讀取稽核歷史（供下月公平輪序）
 *  功能⑥：getLatestBanbiao — 讀 Gmail「班表」標籤最新 Excel 附件（網頁一鍵抓班表）
 *  功能⑦：組員名單雲端主檔、排班草稿（小巫雙重確認）、整批覆寫歷史（統計管理頁用）
 *  功能⑧：休診日雲端主檔（getHolidays/setHolidays，v6.1）——本檔算提醒日、排班.py
 *          算印藥水日，兩邊讀同一個「休診日」分頁，改一個地方兩邊自動一致
 *
 *  v5.4（2026-07-19）：發現這份 v5.3 跟 Streamlit 實際呼叫的 URL 是同一個部署但版本落後、
 *  且比對後發現 v5.3 少了 app.py 會呼叫的 6 個功能（setWeekDraft/getWeekDraft/
 *  setAllScheduleHistory/getMembers/setMembers/setAllAuditHistory），導致這幾個功能
 *  呼叫時 GAS 回「unknown action」。已從舊版本補回這 6 個函式，v5.3 原本的提醒邏輯
 *  （二階段提醒＋防重複）完全沒動。
 *
 *  v5.5（2026-07-19）：整批資料（例如全年389筆排班歷史）用逐列 appendRow() 寫入太慢，
 *  實測連續逾時。改用 writeAllRowsFast_()（Range.setValues() 一次寫入整批），
 *  setWeek/setAllScheduleHistory/setAllAuditHistory/setMembers/setWeekDraft/
 *  writeHistory_ 全部套用，行為不變、只是變快。
 */

/* v6.5（安全稽查H2，2026-08-10 修正過一次）：LINE_TOKEN／WRITE_SECRET 原本是寫死在
 * 這支.gs檔案裡的常數，而這支.gs本身跟著公開repo一起被git追蹤——這代表「換一個
 * 新密鑰」本身並不是真正的修法：不管換成什麼值，只要還是寫在會被commit的檔案裡，
 * push的那一刻就重新外流一次（這件事這一輪修復自己就示範了一次：第一次動手時只是
 * 把WRITE_SECRET換成新的隨機字串、卻還是直接寫進.gs跟接續包.md裡，等於立刻又外洩
 * 了新密鑰，後來才發現問題所在並改成這裡的做法）。真正的解法是密鑰完全不出現在
 * 任何會被commit的檔案裡，改成從 Apps Script 專案自己的「指令碼屬性」
 * （Script Properties，只存在Apps Script後台，不會被git追蹤、也不會顯示在原始碼裡）
 * 讀取。
 *
 * ⚠️ 部署這版之後，第一次執行前必須先手動設定，否則兩個值都會是 null：
 *   Apps Script 編輯器 → 左側齒輪圖示「專案設定」→ 最下面「指令碼屬性」→
 *   「新增指令碼屬性」，新增兩筆：
 *     WRITE_SECRET = （跟 Streamlit Cloud 後台 Secrets 的 WRITE_SECRET 設一樣的值）
 *     LINE_TOKEN   = （目前的 LINE Channel access token，沒有要重新Reissue就填舊值）
 *   這兩個值只有使用者跟 Apps Script 後台知道，不會出現在任何git commit裡，這才是
 *   真正把密鑰從公開repo拿掉的做法（AI 不會知道、也不需要知道實際值是什麼）。
 * WRITE_SECRET 沒設定時 doPost 會直接全部拒絕（fail closed，見下方檢查邏輯），
 * 不會因為兩邊剛好都是 null/undefined 而意外放行。 */
var LINE_TOKEN   = PropertiesService.getScriptProperties().getProperty('LINE_TOKEN');
var WRITE_SECRET = PropertiesService.getScriptProperties().getProperty('WRITE_SECRET');

// ★休診日的唯一來源＝試算表的「休診日」分頁（欄位：日期, 說明），格式 "2026-01-01"。
//   週日自動跳過，不用列在裡面。要新增/刪除休診日，請到 Streamlit「📊 統計管理 →
//   🗓 休診日」編輯，或直接改試算表那個分頁——排班演算法（排班.py 的 prev_treat）
//   跟這裡的 LINE 提醒（prevWorkday_）都讀同一份，不會再出現兩邊對不上的情況。
//
// ⚠️ 下面這個陣列**不是維護入口**，只是「休診日分頁還不存在時」用來建立分頁的一次性
//   種子（v6.1 之前的舊資料搬家用）。分頁一旦建立，就一律以分頁為準，改這裡沒有用。
var HOLIDAY_SHEET = "休診日";

/* v6.3：「排班草稿」分頁的表頭。原本只有 4 欄（週次/印日期/區/姓名），但 app.py 的
 * push_week_draft() 送的是 6 欄——[週次] + [印日期, 區, 姓名, 🔺跨區, 治療欄key]，
 * 欄數對不上，Range.setValues() 每次都拋例外，玉繡按「💾 備份草稿」或「產生定案」
 * 一律看到「暫存失敗」。而且 app.py 讀回來時本來就預期有第5欄（治療欄key）才能走
 * 「零碰撞」那條路（同一個印藥水日有多人時不用靠日期猜是哪一格），等於這個功能
 * 從加入以來就沒真正生效過。表頭補成 6 欄，跟兩端實際的資料格式對齊。 */
var DRAFT_HEADERS = ["週次","印日期","區","姓名","跨區","治療欄"];
var EXTRA_HOLIDAYS = [
  // "2026-01-01",
  // "2026-02-16",
];


/* ━━━━━━━━━━ doPost（LINE webhook ＋ 網頁 API）━━━━━━━━━━ */
function doPost(e) {
  try {
    var body = JSON.parse(e.postData.contents);
    var ss = SpreadsheetApp.getActiveSpreadsheet();

    // ── LINE webhook（有 events 欄位，沒有 action）── 這個分支在 WRITE_SECRET
    // 檢查**之前**，設計上就是給 LINE 平台呼叫、不帶密鑰（見下方安全稽查M2說明）。
    if (body.events) {
      var sh = ensureSheet_(ss, "userid", ["時間","事件","userId","傳來的文字"]);
      (body.events || []).forEach(function(ev) {
        var uid = ev.source && ev.source.userId;
        var text = (ev.type === "message" && ev.message && ev.message.type === "text")
                   ? ev.message.text : "";
        // v6.5（安全稽查M3）：這裡完全不驗證密鑰，text 是任何人傳給LINE官方帳號的
        // 訊息內容，最容易被拿來塞公式的一條路——傳「=IMPORTXML(...)」這種文字，
        // 玉繡打開這份試算表時就會被自動執行。跳脫成純文字。
        if (uid) sh.appendRow([new Date(), ev.type, uid, _escapeFormulaCell_(text)]);
      });
      return ContentService.createTextOutput("OK");
    }

    // ── 網頁 API（需要暗號）── v6.5：WRITE_SECRET 改讀指令碼屬性，若忘記設定會是
    // null——加 !WRITE_SECRET 這個條件確保「沒設定」一律當拒絕（fail closed），不會
    // 因為呼叫端剛好也送 secret:null/沒帶secret欄位而意外通過驗證。
    if (!WRITE_SECRET || body.secret !== WRITE_SECRET) {
      return jsonOut_({ok: false, error: "wrong secret"});
    }

    var action = body.action || "";

    if (action === "setWeek") {
      // v3.59（demo階段，尚未定案）：第4欄「治療日」——印藥水日跟實際要給病人用的
      // 治療日不是同一天（白班提前1天印、小夜提前2天印），LINE提醒只講印日期，
      // 同仁看訊息會搞不清楚這次印的是「明天」還是「後天」要用的藥水。
      var sh2 = ensureSheet_(ss, "本週名單", ["印日期","區","姓名","治療日"]);
      writeAllRowsFast_(sh2, ["印日期","區","姓名","治療日"], body.rows || []);
      // v5.9：名單送到的當下，立刻補發「已經過期還沒發過」的提醒，不用等隔天9點多的
      // 固定排程——這樣不管玉繡幾點送出名單，只要有人的提醒窗口已經過了，送出的當下
      // 就會馬上補發，不會卡在「送太晚、當天排程已經跑過」這個縫隙裡（見接續包第二十節）。
      try { sendReminders(true); } catch (e) { Logger.log("setWeek 補發提醒失敗：" + e); }
      return jsonOut_({ok: true, count: (body.rows || []).length});
    }

    if (action === "getScheduleHistory") {
      return jsonOut_({ok: true, rows: sheetToArray_(ss, "排班歷史")});
    }

    if (action === "setScheduleHistory") {
      Logger.log("setScheduleHistory 收到 key=" + JSON.stringify(body.key)
                 + " rows筆數=" + ((body.rows || []).length)
                 + " 第一筆=" + JSON.stringify((body.rows || [])[0])
                 + " ss.getId()=" + ss.getId()
                 + " ss.getName()=" + ss.getName());
      var beforeCount = sheetToArray_(ss, "排班歷史").length;
      writeHistory_(ss, "排班歷史", ["週次","卡號","姓名","狀態","治療日"],
                    body.key, body.rows || []);
      var afterCount = sheetToArray_(ss, "排班歷史").length;
      Logger.log("setScheduleHistory 寫入前列數=" + beforeCount + " 寫入後列數=" + afterCount);
      return jsonOut_({ok: true, before: beforeCount, after: afterCount,
                        ssId: ss.getId(), ssName: ss.getName(),
                        gotRows: (body.rows || []).length, gotKey: String(body.key)});
    }

    if (action === "setAllScheduleHistory") {
      var shAll = ensureSheet_(ss, "排班歷史", ["週次","卡號","姓名","狀態","治療日"]);
      writeAllRowsFast_(shAll, ["週次","卡號","姓名","狀態","治療日"], body.rows || []);
      return jsonOut_({ok: true});
    }

    if (action === "getAuditHistory") {
      return jsonOut_({ok: true, rows: sheetToArray_(ss, "稽核歷史")});
    }

    if (action === "setAuditResult") {
      writeHistory_(ss, "稽核歷史", ["月份","卡號","姓名","狀態","位置"],
                    body.key, body.rows || []);
      return jsonOut_({ok: true});
    }

    if (action === "setAllAuditHistory") {
      var headersAud = ["月份","卡號","姓名","狀態","位置"];
      var shAudAll = ensureSheet_(ss, "稽核歷史", headersAud);
      var dataAud = shAudAll.getLastRow() > 0 ? shAudAll.getDataRange().getValues() : [headersAud];
      // 保留草稿與意見回饋，清除正常月份和統計重建記錄
      var keptAud = [];
      for (var iAud = 1; iAud < dataAud.length; iAud++) {
        var mAud = String(dataAud[iAud][0]).trim();
        if (mAud === "草稿" || mAud.indexOf("意見-") === 0) keptAud.push(dataAud[iAud]);
      }
      writeAllRowsFast_(shAudAll, headersAud, keptAud.concat(body.rows || []));
      return jsonOut_({ok: true});
    }

    if (action === "getMembers") {
      var shMem = ensureSheet_(ss, "組員名單", ["卡號","姓名"]);
      return jsonOut_({ok: true, rows: shMem.getDataRange().getValues()});
    }

    if (action === "setMembers") {
      var shMem2 = ensureSheet_(ss, "組員名單", ["卡號","姓名"]);
      writeAllRowsFast_(shMem2, ["卡號","姓名"], body.rows || []);
      return jsonOut_({ok: true});
    }

    // ── 休診日（v6.1）：唯一來源，排班.py 與本檔的 prevWorkday_ 都讀這一份 ──
    if (action === "getHolidays") {
      // 先呼叫 getHolidaySet_ 是為了讓分頁不存在時自動建立（含舊種子搬家），
      // 這樣 app.py 第一次讀就能拿到正常的表頭而不是空回應。
      getHolidaySet_("Asia/Taipei");
      var shHol = ensureSheet_(ss, HOLIDAY_SHEET, ["日期","說明"]);
      return jsonOut_({ok: true, rows: shHol.getDataRange().getValues()});
    }

    if (action === "setHolidays") {
      var shHol2 = ensureSheet_(ss, HOLIDAY_SHEET, ["日期","說明"]);
      writeAllRowsFast_(shHol2, ["日期","說明"], body.rows || []);
      _HOLIDAY_CACHE = null;                 // 同一次執行若後續要算日期，要吃到新清單
      return jsonOut_({ok: true, count: (body.rows || []).length});
    }

    if (action === "getWeekDraft") {
      var shDraft = ensureSheet_(ss, "排班草稿", DRAFT_HEADERS);
      return jsonOut_({ok: true, rows: shDraft.getDataRange().getValues()});
    }

    if (action === "setWeekDraft") {
      var shDraft2 = ensureSheet_(ss, "排班草稿", DRAFT_HEADERS);
      writeAllRowsFast_(shDraft2, DRAFT_HEADERS, body.rows || []);
      return jsonOut_({ok: true, count: (body.rows || []).length});
    }

    if (action === "sendAuditNotice") {
      var map2 = buildUserMap_(ss);
      // v6.5（安全稽查M1）：month/position 原本是呼叫端傳什麼就原封不動拼進LINE訊息，
      // 沒有任何長度/字元限制——正常情況下這兩個值來自app.py自己組的月份字串跟
      // 區/組/班次組合，本來就是短字串，但 doPost 本身只驗證WRITE_SECRET，一旦密鑰
      // 外流，任何人都能透過這個action塞入任意長字串當成「稽核通知」內容發出去，
      // 等於借工會官方帳號名義做社交工程/釣魚。用白名單字元+長度上限收斂，擋掉這條路。
      var month = _sanitizeMsgField_(body.month || "", 20);
      var sent2 = 0, miss2 = 0, failed2 = 0, failedNames = [];
      (body.notices || []).forEach(function(n) {
        var uid3 = map2[n.name];
        if (!uid3) { Logger.log("缺 userId（稽核通知）：" + n.name); miss2++; return; }
        var position = _sanitizeMsgField_(n.position || "", 30);
        // v6.2（#14）：LINE 真的送失敗時要算成失敗、回報給網頁，不能一律 sent2++
        if (pushLine_(uid3, "📋 " + month + " 你這個月負責【" + position + "】稽核藥水，請自行安排兩天進行稽核。🙏")) {
          sent2++;
        } else {
          failed2++; failedNames.push(n.name);
        }
      });
      Logger.log("稽核通知：發 " + sent2 + " 人，缺 userId " + miss2 + " 人，LINE發送失敗 " + failed2 + " 人");
      return jsonOut_({ok: true, sent: sent2, miss: miss2,
                       failed: failed2, failedNames: failedNames});
    }

    if (action === "getLatestBanbiao") {
      var label = GmailApp.getUserLabelByName("班表");
      var threads = label ? label.getThreads(0, 30) : [];
      var bestAtt = null, bestDate = null;
      for (var ti = 0; ti < threads.length; ti++) {
        var msgs = threads[ti].getMessages();
        for (var mi = 0; mi < msgs.length; mi++) {
          var md = msgs[mi].getDate();
          var atts = msgs[mi].getAttachments();
          for (var ai = 0; ai < atts.length; ai++) {
            if (atts[ai].getName().toLowerCase().indexOf(".xls") >= 0) {
              if (!bestDate || md > bestDate) { bestDate = md; bestAtt = atts[ai]; }
            }
          }
        }
      }
      if (!bestAtt) {
        return jsonOut_({ok: false, error: "找不到『班表』標籤下的 Excel 附件（請確認班表信已進來並貼上『班表』標籤）"});
      }
      return jsonOut_({
        ok: true,
        filename: bestAtt.getName(),
        date: Utilities.formatDate(bestDate, "Asia/Taipei", "yyyy-MM-dd HH:mm"),
        b64: Utilities.base64Encode(bestAtt.getBytes())
      });
    }

    return jsonOut_({ok: false, error: "unknown action: " + action});
  } catch(err) {
    return jsonOut_({ok: false, error: String(err)});
  }
}

function doGet() { return ContentService.createTextOutput("ok"); }


/* ━━━━━━━━━━ 上班日工具（跳過週日 + 休診日）━━━━━━━━━━ */

/* v6.1：休診日改讀試算表「休診日」分頁（唯一來源，跟 排班.py 讀的是同一份）。
 * ★快取：prevWorkday_() 每個人最多會往回試 21 天、每天都問一次 isWorkday_()，
 *   12 個人就是好幾百次；沒有快取的話會把 Sheets API 打爆、執行也會變超慢。
 *   這個變數是「同一次執行」內有效（Apps Script 每次 doPost/觸發器都是全新執行，
 *   所以不會拿到隔夜的舊資料）。
 * ★型別陷阱：Sheets 會把 "2026-01-01" 存成日期型別，getValues() 回傳 Date 物件，
 *   直接 String() 會變 "Wed Jan 01 2026 00:00:00 GMT+0800"，永遠比不中 yyyy-MM-dd。
 *   一律先過 normDate_() 正規化。
 */
var _HOLIDAY_CACHE = null;
function getHolidaySet_(tz) {
  if (_HOLIDAY_CACHE) return _HOLIDAY_CACHE;
  var set = {};
  try {
    var ss = SpreadsheetApp.getActiveSpreadsheet();
    var sh = ss.getSheetByName(HOLIDAY_SHEET);
    if (!sh) {
      // 分頁還不存在 → 建立，並把舊的 EXTRA_HOLIDAYS 種子搬進去（一次性搬家）。
      // 之後這個分頁就是唯一來源，改陣列不再有任何效果。
      sh = ss.insertSheet(HOLIDAY_SHEET);
      var seed = [["日期", "說明"]];
      for (var si = 0; si < EXTRA_HOLIDAYS.length; si++) {
        seed.push([EXTRA_HOLIDAYS[si], "（v6.1 從程式碼搬過來的舊資料）"]);
      }
      sh.getRange(1, 1, seed.length, 2).setValues(seed);
      Logger.log("已建立「" + HOLIDAY_SHEET + "」分頁，搬入種子 " + EXTRA_HOLIDAYS.length + " 筆");
    }
    var rows = sh.getDataRange().getValues();
    for (var i = 1; i < rows.length; i++) {
      var s = normDate_(rows[i][0], tz);
      if (/^\d{4}-\d{2}-\d{2}$/.test(s)) set[s] = true;
      else if (String(rows[i][0]).trim()) Logger.log("休診日格式不對，已略過：" + rows[i][0]);
    }
  } catch (e) {
    // 讀不到分頁（權限/API 暫時失敗）→ 退回程式碼裡的種子，並記 log。
    // 寧可用舊清單也不要當成「完全沒有休診日」而把提醒日算錯。
    Logger.log("讀取休診日分頁失敗，暫時改用 EXTRA_HOLIDAYS 種子：" + e);
    for (var k = 0; k < EXTRA_HOLIDAYS.length; k++) set[EXTRA_HOLIDAYS[k]] = true;
  }
  _HOLIDAY_CACHE = set;
  return set;
}

function isWorkday_(d, tz) {
  if (d.getDay() === 0) return false;                       // 週日休
  var s = Utilities.formatDate(d, tz, "yyyy-MM-dd");
  return !getHolidaySet_(tz)[s];                            // 不在休診清單
}
/** 嚴格「之前」最近的上班日 */
function prevWorkday_(d, tz) {
  var x = new Date(d.getTime());
  for (var i = 0; i < 21; i++) {
    x = new Date(x.getTime() - 24 * 60 * 60 * 1000);
    if (isWorkday_(x, tz)) return x;
  }
  return x;
}
/** "yyyy-MM-dd" → Date（本地時間正午，避時區誤差） */
function parseYmd_(s) {
  var m = String(s).trim().match(/^(\d{4})-(\d{1,2})-(\d{1,2})$/);
  if (!m) return null;
  return new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]), 12, 0, 0);
}

// v6.6（2026-12-25，使用者實際回報：提醒訊息「要印一區的藥水」太簡潔，希望講清楚
// 幾月幾號、星期幾）：純粹的文字呈現小改動，不影響任何判斷邏輯。
function _weekdayCh_(d) {
  return ["週日","週一","週二","週三","週四","週五","週六"][d.getDay()];
}


/* ━━━━━━━━━━ 每日提醒（錨定「印藥水日」；兩層＋防重複＋補發）━━━━━━━━━━
 * v5.9（2026-07-21）加補發機制：v5.8修好「算錯天」之後，又發生「林欣儀/高翠盈這次
 *   完全沒收到提醒」——查證後發現不是bug，是那週名單送進雲端的時間(7/19傍晚)，晚於
 *   她們倆提醒窗口該發生的日子(7/17~18)，daily trigger當時執行時名單根本還沒進來，
 *   之後也沒有任何機制會回頭補發。玉繡就算照平常週日送出下週名單，只要有人印藥水日
 *   落在週一，提前提醒該發的日子是週六，一樣會卡到同樣的縫——不是「送太晚」的問題，
 *   是「每天只固定檢查一次」這個機制本身沒有補救漏接的能力。
 *   解法：`setWeek` 收到新名單、寫入本週名單的當下，立刻呼叫 sendReminders(true)
 *   （catchUp模式）——只要有人的提醒窗口「今天或更早」就已經到期、但還沒發過，馬上
 *   補發，不用等隔天固定排程。原本的每日固定觸發（呼叫 sendReminders()，不帶參數）
 *   完全不受影響，還是只在「精準等於今天」才發，行為不變。
 * ★防重複：v5.9 改成掃「提醒紀錄」全部歷史列建立 dedup key（不再只看「今天」寫入的
 *   那幾列）——因為補發可能發生在跟「精準當天」不同的日子，舊版只比對「今天」會讓
 *   隔天的固定排程誤判成沒發過、重複發送一次。
 * 第一層（提前）：印藥水日的前一個上班日 → 「🔔 記得 M/d 要印…」
 * 第二層（當天）：印藥水日當天             → 「⚠️ 今天 M/d 要印…」
 * catchUp=true 時，這兩層的判斷從「精準等於今天」放寬成「今天或更早（已經過期還沒發）」。
 */
function sendReminders(catchUp) {
  var ss = SpreadsheetApp.getActiveSpreadsheet();
  var tz = "Asia/Taipei";
  var todayStr = Utilities.formatDate(new Date(), tz, "yyyy-MM-dd");

  var sh = ss.getSheetByName("本週名單");
  if (!sh) { Logger.log("找不到『本週名單』分頁"); return; }
  var rows = sh.getDataRange().getValues();
  var head = rows[0].map(function(x) { return String(x).trim(); });
  var iD = head.indexOf("印日期"); if (iD < 0) iD = head.indexOf("上班日");
  var iZ = head.indexOf("區"), iN = head.indexOf("姓名");
  // v3.59（demo階段，尚未定案）：舊資料/舊版app.py送來的列沒有這欄，iT會是-1，
  // 下面讀取時用 iT>=0 判斷，沒有就留空字串，訊息會省略這段、不會整個壞掉。
  var iT = head.indexOf("治療日");

  var map = buildUserMap_(ss);
  // v6.4 修正（獨立稽查低-14）：以前 bucket 只用姓名當 key，同一人「雙印」（一週印
  // 兩次、兩個不同印藥水日）時，第二筆會被 `if (!bucket[nm2])` 擋掉、日期永遠停在
  // 第一筆——實測（名單8/14才送達，潘冠秀8/10一區、8/13二區兩筆）：她只收到8/10
  // 那則補發通知，8/13那筆完全沒發、也補不回來（固定排程要求 Pstr===todayStr，
  // 8/13已經過了），而且 v6.0 健康檢查會**每天**重發同一則「潘冠秀(8/13印)沒收到
  // 提醒」給玉繡，直到下週名單覆蓋為止，造成警報疲勞。
  // 改成 key 用「姓名|印藥水日」，雙印的兩個日期各自獨立成一則提醒；一天內同一人
  // 同一天印兩個區的正常情況（同一 key）維持原本「areas 合併成一則」的行為不變。
  var advance = {};   // (姓名|印藥水日) → {name, areas:[], printStr}
  var sameday = {};   // (姓名|印藥水日) → {name, areas:[], printStr}

  for (var r = 1; r < rows.length; r++) {
    var dStr = normDate_(rows[r][iD], tz);                  // 名單上的日期 = 印藥水日本身（v5.8修正，不用再往前推）
    var dd = parseYmd_(dStr);
    if (!dd) continue;
    var pDay = dd;                                          // 印藥水日 = 名單存的日期本身
    var aDay = prevWorkday_(pDay, tz);                      // 提前日 = 印藥水日的前一個上班日
    var Pstr = Utilities.formatDate(pDay, tz, "yyyy-MM-dd");
    var Astr = Utilities.formatDate(aDay, tz, "yyyy-MM-dd");

    var nm2 = String(rows[r][iN]).trim(), area = String(rows[r][iZ]).trim();
    var treatDate = iT >= 0 ? String(rows[r][iT]).trim() : "";
    if (!nm2) continue;

    var bucket = null;
    if (catchUp) {
      // 補發模式：窗口「今天或更早」就算到期，優先歸類到當天(較晚/較急的那一層)
      if (Pstr <= todayStr) bucket = sameday;
      else if (Astr <= todayStr) bucket = advance;
    } else {
      // 平常固定排程：維持原本「精準等於今天」的行為，不變動
      if (Pstr === todayStr) bucket = sameday;
      else if (Astr === todayStr) bucket = advance;
    }
    if (!bucket) continue;

    var bkey = nm2 + "|" + Pstr;   // 雙印時兩個印藥水日各自一個 key，不會互相覆蓋
    if (!bucket[bkey]) bucket[bkey] = {name: nm2, areas: [], printStr: Pstr, treatDate: treatDate};
    if (area && bucket[bkey].areas.indexOf(area) < 0) bucket[bkey].areas.push(area);
  }

  // ★防重複：v5.9 改成掃「提醒紀錄」全部歷史（不再只限今天），因為補發可能發生在
  // 跟「精準當天」不同的日子，只看「今天」會讓dedup在補發後的隔天固定排程時失效。
  var logSh = ensureSheet_(ss, "提醒紀錄", ["日期","類型","姓名","印日","時間"]);
  var sentKeys = {};
  var logRows = logSh.getDataRange().getValues();
  for (var li = 1; li < logRows.length; li++) {
    sentKeys[ logRows[li][1] + "|" + logRows[li][2] + "|" + normDate_(logRows[li][3], tz) ] = true;
  }

  var sent = 0, miss = 0, dup = 0, failed = 0;
  function flush_(todo, type, makeMsg) {
    // v6.4（低-14 續）：todo 的 key 現在是「姓名|印藥水日」的組合鍵 bkey，不再是
    // 單純姓名，所以底下所有「真人姓名」的用途（查 userId、寫入提醒紀錄、log）
    // 都必須改用 info.name，不能再直接用迴圈變數 name（否則 map[name] 查無此人、
    // 提醒紀錄寫進去的姓名欄會變成「潘冠秀|2026-08-10」這種怪字串）。
    for (var bkey in todo) {
      var info = todo[bkey];
      var name = info.name;
      var key = type + "|" + name + "|" + info.printStr;
      if (sentKeys[key]) { dup++; continue; }              // 已經發過(不管是哪一天發的) → 跳過
      var uid2 = map[name];
      if (!uid2) { Logger.log("缺 userId：" + name); miss++; continue; }
      // v6.6：原本只有「M/d」，使用者反映太簡潔，看不出是星期幾，加上中文星期。
      var _printDate = parseYmd_(info.printStr);
      var md = Utilities.formatDate(_printDate, tz, "M/d") + "(" + _weekdayCh_(_printDate) + ")";
      var zone = info.areas.join("、");
      var zpart = zone ? ("「" + zone + "」") : "";
      // v3.59（demo階段，尚未定案）：使用者反映只看「印日期」會忘記這批藥水是給
      // 哪一天治療用的（白班提前1天印、小夜提前2天印，印日期≠治療日）。把
      // 「治療日」（排班.py已經算好的「週X M/D」格式）轉成跟印日期一致的
      // 「M/D(週X)」樣式，插進「要印...的藥水」這句裡。沒有這欄資料（例如舊版
      // app.py送來的資料還沒含這欄）就整段省略，不強求。
      var treatLabel = "";
      if (info.treatDate) {
        var _tm = info.treatDate.match(/^(週[一二三四五六日])(\d{1,2}\/\d{1,2})$/);
        treatLabel = _tm ? (_tm[2] + "(" + _tm[1] + ")") : info.treatDate;
      }
      // v6.2（#16）：印藥水日已經過去了才補發的情況，文案要講清楚是補發，
      // 不能照講「今天」——那個日期根本不是今天，同仁會看不懂或以為排錯。
      var overdue = info.printStr < todayStr;
      // v6.2（#14）：只有真的送成功才寫「提醒紀錄」。送失敗就不寫，讓下一次執行
      // 自動重試，v6.0 健康檢查也才抓得到「這個人完全沒有紀錄」。
      if (!pushLine_(uid2, makeMsg(md, zpart, overdue, treatLabel))) {
        Logger.log("發送失敗，不寫提醒紀錄以便下次重試：" + type + "|" + name + "|" + info.printStr);
        failed++;
        continue;
      }
      logSh.appendRow([todayStr, type, name, info.printStr, new Date()]);
      sentKeys[key] = true;
      sent++;
    }
  }
  flush_(advance, "前一天", function(md, zpart, overdue, treatLabel) {
    // 提前提醒這一層的印藥水日一定還沒到（catchUp 只在 Pstr > todayStr 時歸到這層），
    // 所以照原本的講法即可，overdue 不會是 true。
    var treatPart = treatLabel ? (treatLabel + "的") : "";
    return "🔔 記得 " + md + " 要印" + zpart + treatPart + "藥水喔！🙏";
  });
  flush_(sameday, "當天", function(md, zpart, overdue, treatLabel) {
    var treatPart = treatLabel ? (treatLabel + "的") : "";
    return overdue
      ? "⚠️ 補發通知：" + md + " 就要印" + zpart + treatPart + "藥水（這個日期已經過了），如果還沒印請盡快處理 🙏"
      : "⚠️ 今天 " + md + " 就要印" + zpart + treatPart + "藥水喔！別忘了 🙏";
  });

  Logger.log((catchUp ? "[補發]" : "[固定排程]") + "提醒完成：提前 " + Object.keys(advance).length + " 人、當天 "
             + Object.keys(sameday).length + " 人，實發 " + sent + " 則，已發過跳過 " + dup
             + " 則，缺 userId " + miss + " 次，LINE發送失敗 " + failed + " 則（今天 " + todayStr + "）");

  // v6.0：主動健康檢查，發現有人完全沒收到提醒就直接通知玉繡，不用等同仁自己反映
  try { checkMissedReminders_(ss, tz, todayStr, sentKeys, map); } catch (e) { Logger.log("健康檢查失敗：" + e); }
}

/* ━━━━━━━━━━ 健康檢查：主動抓漏（v6.0，2026-07-21）━━━━━━━━━━
 * 使用者反映「有些同仁沒收到提醒也不會主動告知」——光靠v5.9的補發機制還是被動的
 * （只在setWeek送出的當下補一次），如果補發之後還是漏了(例如缺userId、發送當下
 * 出錯)，沒有人會知道。這裡在每次sendReminders()執行完，順便掃一次「本週名單」
 * 裡所有印藥水日「今天或已過」的人，檢查「提醒紀錄」裡有沒有他至少一則紀錄
 * （前一天或當天任一則都算）。完全查無紀錄的人，直接組成清單發LINE通知玉繡本人
 * （對照表裡的「邱玉繡」），變成系統主動抓漏、不用等同仁反映才知道。
 * 同一人同一天會每次執行都重複通知，直到問題解決為止——這是刻意的，玉繡是管理者，
 * 沒解決前持續提醒比漏掉不通知更安全。
 */
function checkMissedReminders_(ss, tz, todayStr, sentKeysAll, map) {
  var sh = ss.getSheetByName("本週名單");
  if (!sh) return;
  var rows = sh.getDataRange().getValues();
  var head = rows[0].map(function(x) { return String(x).trim(); });
  var iD = head.indexOf("印日期"); if (iD < 0) iD = head.indexOf("上班日");
  var iN = head.indexOf("姓名");
  if (iD < 0 || iN < 0) return;

  var missed = [], seen = {};
  for (var r = 1; r < rows.length; r++) {
    var dd = parseYmd_(normDate_(rows[r][iD], tz));
    if (!dd) continue;
    var Pstr = Utilities.formatDate(dd, tz, "yyyy-MM-dd");
    if (Pstr > todayStr) continue;                     // 印藥水日還沒到，還不用檢查
    var nm2 = String(rows[r][iN]).trim();
    var seenKey = nm2 + "|" + Pstr;
    if (!nm2 || seen[seenKey]) continue;
    seen[seenKey] = true;
    var hasAdvance = sentKeysAll["前一天|" + nm2 + "|" + Pstr];
    var hasSameday = sentKeysAll["當天|" + nm2 + "|" + Pstr];
    if (!hasAdvance && !hasSameday) {
      missed.push(nm2 + "(" + Utilities.formatDate(dd, tz, "M/d") + "印)");
    }
  }
  if (missed.length === 0) return;

  var adminUid = map["邱玉繡"];
  if (!adminUid) { Logger.log("健康檢查發現漏發但找不到玉繡的userId：" + missed.join("、")); return; }
  var notified = pushLine_(adminUid,
    "⚠️ 小幫手健康檢查：以下人員的印藥水提醒完全沒有任何發送紀錄，麻煩人工確認一下——\n"
    + missed.join("、")
    + "\n（可能原因：本週名單送達時間晚於提醒窗口、缺userId對照、或發送當下出錯）");
  // v6.2（#14）：連這則警告都送不出去，代表 LINE 端整個有問題（token 失效之類），
  // 一定要在 log 講清楚，否則會變成「系統以為通知過了、其實沒人知道」的雙重靜默。
  Logger.log("健康檢查：發現 " + missed.length + " 人完全沒收到提醒："
             + missed.join("、")
             + (notified ? " → 已通知玉繡" : " → ⚠️ 連通知玉繡的 LINE 訊息都發送失敗！"));
}


/* ━━━━━━━━━━ 試算表選單（手動工具）━━━━━━━━━━ */
function onOpen() {
  SpreadsheetApp.getUi().createMenu("📋 藥水小幫手")
    .addItem("清空本週名單", "clearWeek")
    .addItem("測試：發 LINE 給自己", "testSelf")
    .addToUi();
}
function clearWeek() {
  var sh = SpreadsheetApp.getActiveSpreadsheet().getSheetByName("本週名單");
  if (!sh) return;
  sh.clearContents();
  sh.appendRow(["印日期","區","姓名"]);
  SpreadsheetApp.getUi().alert("✅ 本週名單已清空");
}
function testSelf() {
  pushLine_("U04e906cc9268998aa4f8edf69286858f", "🔔 測試：小幫手正常運作 🙏");
}
function testGetLatestBanbiao() {
  var label = GmailApp.getUserLabelByName("班表");
  var threads = label ? label.getThreads(0, 30) : [];
  var bestAtt = null, bestDate = null;
  for (var ti = 0; ti < threads.length; ti++) {
    var msgs = threads[ti].getMessages();
    for (var mi = 0; mi < msgs.length; mi++) {
      var md = msgs[mi].getDate();
      var atts = msgs[mi].getAttachments();
      for (var ai = 0; ai < atts.length; ai++) {
        if (atts[ai].getName().toLowerCase().indexOf(".xls") >= 0) {
          if (!bestDate || md > bestDate) { bestDate = md; bestAtt = atts[ai]; }
        }
      }
    }
  }
  Logger.log(bestAtt ? ("找到：" + bestAtt.getName() + "（" + bestDate + "）")
                     : "沒找到『班表』標籤下的 Excel 附件");
}


/* ━━━━━━━━━━ 工具函式 ━━━━━━━━━━ */
function jsonOut_(obj) {
  return ContentService.createTextOutput(JSON.stringify(obj))
                       .setMimeType(ContentService.MimeType.JSON);
}
function ensureSheet_(ss, name, headers) {
  var sh = ss.getSheetByName(name);
  if (!sh) { sh = ss.insertSheet(name); sh.appendRow(headers); }
  return sh;
}
function sheetToArray_(ss, name) {
  var sh = ss.getSheetByName(name);
  if (!sh || sh.getLastRow() < 1) return [];
  return sh.getDataRange().getValues();
}
/* 一次寫入整批列（setValues 只有 1 次 API 呼叫），取代逐列 appendRow()（N 次 API 呼叫）。
 * 逐列寫入在資料量大（例如整年 300~400 列歷史）時很容易逾時，這是 2026-07-19 發現的效能問題。 */
/* ⚠️ v6.3 重要修正：原本第一行就 sh.clearContents()，然後才 setValues()。
 * 只要 setValues() 因為任何原因失敗（最常見：某一列的欄數跟表頭對不上，Google 會直接
 * 拋例外），分頁就會停在「已經清空、但新資料沒寫進去」的狀態——**資料整份消失**。
 * 這不是假設，是 2026-08-02 實際重現出來的：「排班草稿」就是這樣每次被清成空的。
 * 而這個函式同時被 setWeek(本週名單)、setAllScheduleHistory(排班歷史)、setMembers
 * (組員名單)、writeHistory_ 使用——同一顆地雷踩在排班歷史上就是整年資料歸零，
 * 正是這個專案已經出事過好幾次的那種災情（見接續包第十三、十六節）。
 * 改成：先把每一列正規化成表頭寬度（短的補空白），欄數超過表頭就直接丟例外
 * **中止、完全不動原有資料**；全部檢查過了才 clearContents + setValues。 */
/* v6.5（安全稽查M3）：儲存格內容若原封不動用 setValues() 寫入，開頭是
 * =／+／-／@ 的字串會被 Google Sheets 當成公式執行（例如塞入
 * =IMPORTXML(...)、=HYPERLINK(...)）——只要之後有人（例如玉繡）打開這份
 * 試算表，公式就會自動跑。這系統會把使用者可自由輸入的文字（稽核者姓名、
 * 意見回饋內容等）寫進 Sheets，加一道跳脫，用不到公式的欄位一律當純文字。*/
function _escapeFormulaCell_(v) {
  if (typeof v !== "string") return v;
  if (/^[=+\-@]/.test(v)) return "'" + v;
  return v;
}

function writeAllRowsFast_(sh, headers, rows) {
  var w = headers.length;
  var src = rows || [];
  var norm = [];
  for (var i = 0; i < src.length; i++) {
    var r = src[i] || [];
    if (r.length > w) {
      throw new Error("寫入「" + sh.getName() + "」中止：第 " + (i + 1) + " 筆有 " + r.length
                      + " 欄，超過表頭的 " + w + " 欄。原有資料未被更動。");
    }
    var row = r.slice().map(_escapeFormulaCell_);
    while (row.length < w) row.push("");     // 短的補空白，setValues 才不會抱怨
    norm.push(row);
  }
  // 到這裡才動真格的：前面任何一列有問題都已經丟例外了，不會出現「清空後寫入失敗」
  sh.clearContents();
  var allRows = [headers].concat(norm);
  sh.getRange(1, 1, allRows.length, w).setValues(allRows);
}
/* v6.4 修正（獨立稽查中-8）：writeAllRowsFast_ 的欄數保護（v6.3）檢查對象是
 * 「送進去的每一列」，但 writeHistory_ 送進去的是「舊資料(kept) + 這次新資料
 * (newRows)」兩批合併——只要分頁裡任何一筆舊資料曾經被人手動多打一欄（例如在
 * F 欄打了句備註），getDataRange() 會把那欄也讀進來，之後**每一次**
 * setScheduleHistory/setAuditResult 都會因為那筆舊資料超欄而整批拋例外中止，
 * 而且錯誤訊息報的「第 N 筆」指的是分頁裡的舊資料、不是這次送的資料，玉繡會
 * 往錯的方向查（以為是這次排班出問題）。資料本身不會消失（v6.3 的保護還在），
 * 但公平輪序從此停止累積，直到有人發現並手動清掉那欄雜訊為止。
 * 改法：kept（舊資料）先截到表頭寬度再合併——截掉的是本來就不算資料的雜訊欄，
 * 不會丟真正的資料；newRows（這次真的要寫的資料）不截，超欄還是要如實拋例外，
 * 因為那才是「呼叫端真的送錯格式」的訊號。 */
function writeHistory_(ss, sheetName, headers, key, newRows) {
  if (!key && newRows.length === 0) return;
  var sh = ensureSheet_(ss, sheetName, headers);
  var w = headers.length;
  var vals = sh.getLastRow() > 0 ? sh.getDataRange().getValues() : [headers];
  var kept = vals.filter(function(r, i) {
    return i === 0 || String(r[0]) !== String(key);
  }).slice(1).map(function(r) { return r.slice(0, w); });   // 舊資料截到表頭寬度
  writeAllRowsFast_(sh, headers, kept.concat(newRows));
}
/* v6.5（安全稽查M1）：LINE訊息文字裡會嵌入呼叫端傳來的自由字串（目前用在
 * sendAuditNotice 的 month/position）時，用這個收斂——只留中英數字/常見標點，
 * 並砍到長度上限，防止密鑰外流時被拿來塞任意文字冒充官方帳號發訊息。*/
function _sanitizeMsgField_(s, maxLen) {
  s = String(s == null ? "" : s);
  s = s.replace(/[^一-鿿0-9A-Za-z\/\-（）()、，,._ ]/g, "");
  return s.slice(0, maxLen);
}

function buildUserMap_(ss) {
  var map = {}, sh = ss.getSheetByName("對照");
  if (!sh) return map;
  var rows = sh.getDataRange().getValues();
  for (var i = 1; i < rows.length; i++) {
    var nm = String(rows[i][0]).trim(), uid = String(rows[i][1]).trim();
    if (nm && uid) map[nm] = uid;
  }
  return map;
}
function normDate_(v, tz) {
  // 用「有沒有 getFullYear」判斷是不是日期物件，不用 instanceof Date——instanceof 只認
  // 同一個 realm 建出來的 Date，遇到別處傳進來的日期物件會判成 false，接著掉進下面的
  // 字串分支，String(日期) 會變 "Mon Feb 16 2026 00:00:00 GMT+0800" 而比不中任何
  // yyyy-MM-dd，日期就被靜默丟掉。休診日(v6.1)整份清單都靠這個函式正規化，不能有這種洞。
  if (v && typeof v.getFullYear === "function") return Utilities.formatDate(v, tz, "yyyy-MM-dd");
  var s = String(v).trim().replace(/\//g, "-");
  var m = s.match(/^(\d{4})-(\d{1,2})-(\d{1,2})$/);
  return m ? (m[1] + "-" + ("0"+m[2]).slice(-2) + "-" + ("0"+m[3]).slice(-2)) : s;
}
/* v6.2 修正（接續包第二十三節待辦#14）：原本 muteHttpExceptions:true 把 LINE API 的
 * 回應整個吞掉，回傳值也沒人看——就算 LINE 回 401(token失效)、403(額度用完)、
 * 400(userId 無效)，程式一樣當作發送成功、照樣寫進「提醒紀錄」、照樣算 sent++。
 * 後果很嚴重：①同仁其實沒收到 ②「提醒紀錄」有假紀錄，dedup 之後永遠不會重試
 * ③v6.0 的健康檢查看到有紀錄就以為沒事，連玉繡都不會被通知——三道防線同時被騙過。
 * 改成檢查 getResponseCode()，只有 2xx 才算成功；失敗回 false 並記下狀態碼與回應內容，
 * 由呼叫端決定「不要寫紀錄、算成失敗」，這樣下一次執行會自動重試、健康檢查也抓得到。
 * 回傳：true=送成功、false=沒送成功。
 */
function pushLine_(uid, text) {
  try {
    var resp = UrlFetchApp.fetch("https://api.line.me/v2/bot/message/push", {
      method: "post", contentType: "application/json",
      headers: {"Authorization": "Bearer " + LINE_TOKEN},
      payload: JSON.stringify({to: uid, messages: [{type: "text", text: text}]}),
      muteHttpExceptions: true
    });
    var code = resp.getResponseCode();
    if (code >= 200 && code < 300) return true;
    Logger.log("LINE 發送失敗 code=" + code + " uid=" + uid
               + " 回應=" + String(resp.getContentText()).slice(0, 300));
    return false;
  } catch (e) {
    Logger.log("LINE 發送例外 uid=" + uid + "：" + e);
    return false;
  }
}
