# The four unbuilt items: ready-to-build specs (research, 2026-12-04)

Source: the "not built" list from the frontend writer. Research only; no code edited.

## 1. Phone camera button (Frontend, M, no backend change)
Where: components/data/item-files.tsx (the Add files control; the allowed types already include jpg, jpeg, png, webp; HEIC is not allowed).
- Add a second button "Take a photo" next to "Add files": `<input type="file" accept="image/*" capture="environment" className="sr-only">`. Show it always on small screens and on touch devices (pointer: coarse).
- Convert every photo to JPEG in the browser before upload (canvas, longest side 2000 px, quality 0.8), because iPhones save HEIC and the files route does not accept it, and to save mobile data.
- After the photo is taken show a preview with "Use this photo" and "Retake". Nothing uploads until "Use this photo".
- Ask "What is it?" with four choices: Crate photo (Gate 2) | Delivery paper (proof of delivery) | Freight invoice | Other. Store the choice in the file's note.
- For Delivery paper or Freight invoice on a job with a shipment, offer "File to the shipment" which calls POST /follow-ups/logistics/{id}/file. For Crate photo, offer "Add to the Gate 2 check".
- 44 px button; a progress bar; if the upload fails show "The photo was not saved. Try again." and keep the photo on screen. Never send anything outside the app.
- Test: iPhone Safari and Android Chrome, a 6 MB photo uploads under 1 MB, a HEIC photo works, a refused file shows the server's plain reason.

## 2. Sage batch history and put-back per file (senior-swe backend, then Frontend, M, one new table)
Backend spec (to go to the coordinator, then senior-swe). Rules: never writes to Sage; scratch DB for tests; migration on the single head, new table only.
- Table sage_export_batches: id, kind (sales_orders | purchase_orders), created_by, created_at, file_name, file_sha256, order_ids (json), status (downloaded | imported | put_back), imported_by, imported_at, put_back_by, put_back_at, put_back_reason.
- Download: create the batch row and mark the orders sent in one transaction, and only after the file bytes were produced; return X-Batch-Id; a failed download marks nothing (BUILD_LIST A7).
- Routes: GET /sage/export/batches?limit= ; POST /sage/export/batches/{id}/imported (operator) ; POST /sage/export/batches/{id}/put-back {reason} (manager; resets exactly the orders of that batch; refused if status is imported unless a manager gives a reason); POST /sage/export/unmark also accepts batch_id. Response models on every route.
- Never: delete a batch, re-mark orders that were put back and re-exported, or change a batch after imported.
- Tests: atomic mark and batch row; failed download marks nothing; put-back resets only that batch; imported batch needs a reason to put back; viewer gets 403; the same orders in a later batch are not double-listed.
Frontend (after the routes exist): the Sage tab lists each file (who, when, how many orders) with "Mark as imported" and "Put back"; the put-back stays available after a reload; copy in plain words ("Put back: these orders go into the next file").

## 3. Vietnamese and Mandarin strings (Frontend, M; needs a native reader and the owner's choice of screens)
Suggested first screens (the owner can change): Today, Email (queue and drafts), Orders list, the job page header and its action buttons, the drafts list, the phone bar. About 45 strings below.
How: a small `t(english)` lookup in lib/language.ts (the English text is the key; unknown text falls back to English; never build a sentence from pieces); no fixed-width buttons; allow 40% longer text; set `lang` on the html element; test with a pseudo-locale (+40%).
DRAFT strings (written by me; every line needs a native reader before release):
| English | Tiếng Việt | 中文 |
|---|---|---|
| Today | Hôm nay | 今天 |
| Email | Email | 邮件 |
| Orders & Sage | Đơn hàng & Sage | 订单与 Sage |
| Contacts | Danh bạ | 联系人 |
| Jobs | Công việc | 项目 |
| Boards | Bảng | 看板 |
| Admin | Quản trị | 管理 |
| Help | Trợ giúp | 帮助 |
| Search | Tìm kiếm | 搜索 |
| + New | + Mới | + 新建 |
| Waiting on you | Đang chờ bạn | 等待您处理 |
| Waiting for your OK | Chờ bạn duyệt | 等待您批准 |
| Needs a reply | Cần trả lời | 需要回复 |
| All mail | Tất cả thư | 全部邮件 |
| Draft a reply | Soạn thư trả lời | 起草回复 |
| Send | Gửi | 发送 |
| Click again to send | Bấm lần nữa để gửi | 再点一次发送 |
| Edit | Sửa | 编辑 |
| Cancel | Hủy | 取消 |
| Save changes | Lưu thay đổi | 保存更改 |
| Undo | Hoàn tác | 撤销 |
| Done | Xong | 完成 |
| Open | Mở | 打开 |
| Approve | Duyệt | 批准 |
| Snooze a day | Hoãn một ngày | 推迟一天 |
| Put back | Trả lại | 放回 |
| Download | Tải xuống | 下载 |
| Late | Trễ | 已延误 |
| Urgent | Khẩn | 紧急 |
| Quote request | Yêu cầu báo giá | 报价请求 |
| Purchase order | Đơn đặt hàng | 采购订单 |
| Sales order | Đơn bán hàng | 销售订单 |
| Vendor | Nhà cung cấp | 供应商 |
| Customer | Khách hàng | 客户 |
| Shipment | Lô hàng | 货运 |
| Packing slip | Phiếu đóng gói | 装箱单 |
| Draft | Bản nháp | 草稿 |
| Approved, not sent | Đã duyệt, chưa gửi | 已批准,未发送 |
| Sent to the vendor | Đã gửi cho nhà cung cấp | 已发送给供应商 |
| Vendor confirmed | Nhà cung cấp đã xác nhận | 供应商已确认 |
| Shipped | Đã giao vận | 已发货 |
| Closed | Đã đóng | 已关闭 |
| Nothing is sent until a person approves it. | Không có gì được gửi đi cho đến khi có người duyệt. | 在有人批准之前,不会发送任何内容。 |
| Nothing was sent. | Chưa gửi gì cả. | 尚未发送任何内容。 |
| Take a photo | Chụp ảnh | 拍照 |

## 4. Leads cleanup (Frontend, S)
- Find tab: rename it "Add leads" (it holds the by-hand form and the CSV paste, which people need). Show the "Search the web" card only when settings.search_enabled is true; when it is off show nothing (no "switched off" paragraph).
- Calculators: remove "Savings calculator" and "Upgrade proposal" from leads-home and show them as a "Calculators" tab beside Wear & quotes in sales-home.
- Keep the default "From your own history" and the Advanced… menu.
