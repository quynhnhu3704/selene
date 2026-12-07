# AI Stylist SELENE

## Phạm vi và source

Triển khai trên `nhutuvan`, nền `4135da5` (working tree sạch lúc bắt đầu).
Giữ một agent: `ChatPipeline → RewriteWorker → RetrievalWorker → ResponseWorker`.
Không đổi provider, embedding, collection, đồng bộ sản phẩm, giỏ hàng, đơn hàng,
thanh toán, phân quyền hoặc cơ chế handoff. Không migration, không dữ liệu sản phẩm giả.

Đã đối chiếu pipeline, ba worker, schemas, prompts/config/deps/API, ba AI client,
memory/preferences, product sync và README sync; model/service/route chi tiết sản phẩm;
Chatbot, hai frontend chat services, Chat Service message model/service/controller,
Gateway và package/requirements. Khác biệt đáng chú ý:

- API thực tế: React `/api/chatbot` → Gateway `/api/v1/chat`; không phải chatbot cũ
  của Product Service. Gateway 60s, Axios 65s.
- Rewrite LLM mặc định tắt cho text; ảnh vẫn dùng Gemini. Styling có nhánh riêng
  trước heuristic cũ để không bị ghi đè thành search/followup.
- Sync dùng các loại khái quát `ao`, `chan_vay`, `quan_dai`, `quan_short`, `dam`,
  `set_bo`, `ao_khoac`, `quan_ao_dai`; dùng lại bộ nhận diện category của rewrite.
- README sync ghi nhánh `nhufix2`, không phải nhánh đang triển khai. Không chạy
  script live sync vì script đó tạo sản phẩm tạm. Không chạy resync/re-embed.
- AI env hiện có `PRODUCT_SUPABASE_SERVICE_ROLE_KEY`, nhưng thiếu
  `PRODUCT_SUPABASE_KEY`. Styling hỗ trợ khóa đã có, chỉ đọc kho theo batch.
- Lịch sử DB trước đây chỉ lưu lời đáp, mất cards sau reload. Nội dung AI styling
  được đóng gói envelope có version trong cột `content` hiện có, giải mã ở model;
  preview và API vẫn trả văn bản thường. Tin cũ và tin CSKH giữ nguyên.

## Luồng xử lý

1. Rewrite phân biệt styling với tìm tương tự, compare, phụ kiện, size, handoff,
   chitchat. Ảnh không chữ trả một câu và hai lựa chọn; frontend giữ ảnh cho lần chọn.
2. Gemini Vision trả `Garment` có type/color/fit/length/pattern/material/style/
   formality/confidence/ambiguity. Chất liệu từ ảnh luôn là suy đoán. Không nhận
   diện người, cơ thể, thương hiệu, size, giá hay ID. Nếu model nhận nhầm loại món
   khách chỉ định, hỏi lại; không sửa thành một mô tả tưởng tượng.
3. Planner giữ anchor bằng ID shop hoặc mô tả món khách; tạo tối đa 3 slot,
   mỗi slot tối đa 2 truy vấn. Cùng batch Jina `retrieval.query`, Qdrant và RRF cũ.
4. Mỗi slot lấy tối đa 8 ứng viên sau lọc category. Đọc tối đa 27 ID hiện hành;
   kiểm tra sản phẩm/category active và biến thể active, stock > 0. Màu + size
   phải khớp cùng biến thể. Giá thiếu/không hữu hạn bị loại. Không tin tồn/giá Qdrant.
5. Composer dùng beam tối đa 24, kiểm tra hard constraints trước chấm điểm.
   Không trùng ID/vai trò; set/đầm là trang phục đầy đủ; không cộng giá món khách.
   Chỉ trả 1–3 bộ có khác biệt về loại, màu, phom, độ dài hoặc style.
6. Response gửi dữ liệu có cấu trúc, không gửi lại ảnh. Gemini chỉ được sắp xếp
   các ID lý do đã áp dụng; hệ thống dựng lời giải thích từ các câu rule đã duyệt.
   Không dùng prose tự do của LLM làm tên hàng/giá/lý do. LLM lỗi vẫn có lời đáp.
7. UI dùng cards cũ, route `/san-pham/:id`, nhóm theo outfit, tổng giá shop,
   không lặp thêm danh sách `products`. Không đổi stylesheet toàn app.

### State và lưu lịch sử

`styling_state` chứa session ID, anchor, bộ trước và điều kiện. Không có base64.
Frontend chỉ lấy state từ tin AI mới nhất trong đúng session, không tìm ngược
qua một lượt search không liên quan. Backend revalidate mọi ID/giá/biến thể ở lượt sau;
state từ client **không phải bằng chứng tồn kho hay quyền truy cập**.

Đổi một món: chỉ retrieval slot đó, revalidate các ID được giữ. Đổi gu/ngân sách:
đánh giá lại. Đổi chính anchor chỉ được làm khi khách yêu cầu đổi loại món đó.
Không có state server toàn cục nên không lẫn hai phiên. Guest dùng lịch sử localStorage
hiện có; user đăng nhập dùng Chat Service envelope `selene_styling_v1` trong `content`.
Model gắn state vào conversation ID thực khi sync guest. Memory summary chỉ đọc text
đã bóc envelope. Không đổi schema/bảng message.

## Dữ liệu quy tắc và xu hướng

`app/data/styling_rules.json`: 26 quy tắc nền. Schema Pydantic: `Rule` trong
`app/services/styling_rules.py`; mảng tối đa 300 record, file tối đa 512 KB,
ID duy nhất, field lạ bị từ chối, trọng số hữu hạn [-1,1].

Mỗi rule: `rule_id`, `enabled`, `anchor_types`, `complement_types`, `occasion`,
`style`, `condition`, `weight`, `reason_template`, `source`, `version`.
Các field list có thể bỏ trống. Nhãn style dùng lại `user_preference_service`:
`cong_so`, `nang_dong`, `nu_tinh`, `du_tiec`, `di_bien`.
Occasion: `cong_so`, `di_choi`, `du_tiec`, `du_lich`, `hang_ngay`.

Condition hỗ trợ: `pair`, `neutral`, `accent`, `analogous`, `contrast`,
`too_many_accents`, `pattern_balance`, `fit_balance`, `midi_waist`, `outer_length`,
`occasion`, `style`, `hot`, `rain`, `cold`, `transition`.
Thêm rule bằng cách sao chép record phù hợp, đổi ID/weight/nhãn/lý do; không cần
sửa worker. Thêm một **loại điều kiện tính toán mới** cần bổ sung hàm scoring.

Ví dụ record trong mảng JSON:

```json
{
  "rule_id": "office-top-skirt-v2",
  "enabled": true,
  "anchor_types": ["ao"],
  "complement_types": ["chan_vay"],
  "occasion": ["cong_so"],
  "condition": "pair",
  "weight": 0.2,
  "reason_template": "Áo và chân váy bổ sung đúng vai trò cho bộ công sở.",
  "source": "SELENE biên tập",
  "version": "2"
}
```

Scoring là heuristic có thể điều chỉnh trong dataset: vai trò/phom khoảng 0.2,
màu 0.12–0.2, dịp 0.25, gu 0.15, budget đạt 0.1, màu cá nhân tối đa 0.08;
trend cộng tổng tối đa 0.1. Đây không phải tỷ lệ đã được nghiên cứu chứng minh.
Thiếu thuộc tính không được cộng điểm tối đa; có warning. Quy tắc thẩm mỹ chỉ là
soft preference; active/stock/ID/role/màu-size yêu cầu/budget là hard constraint.

`app/data/styling_trends.json` mặc định `[]`: chưa có bộ nguồn thời trang đã
biên tập/xác minh để tuyên bố trend hiện tại. Không giả nguồn/ngày truy cập.
Schema `Trend` yêu cầu:

- `trend_id`, `name`, `year`, `enabled`, `version`, `description`.
- `climate_context`: hot/rain/cold/transition, không suy từ tháng hoặc địa lý.
- `applicable_occasions`, `applicable_styles` (nhãn như trên).
- `preferred_colors`, `preferred_materials`, `preferred_pairings` (ít nhất một
  tín hiệu phải khớp hàng thực thì mới được cộng điểm).
- `weight` trong [0,0.1]; `valid_from`, `valid_until`, `verified_at`: YYYY-MM-DD.
- `source_title`, `source_url`: HTTP(S) URL thực đã được người biên tập kiểm chứng.

Validator kiểm tra schema/URL/ngày và chống trùng; **không tự xác minh nội dung URL**.
Người nhập chịu trách nhiệm kiểm chứng nguồn, mốc hiệu lực và ngày kiểm chứng thực.
Không tự fetch URL, scraping hay cập nhật trong chat. Nguồn/metadata chỉ là dữ liệu.
Trend hết hạn/tắt/không khớp kho/không khớp yêu cầu không có tác dụng; không thắng
hard constraints. Test trend dùng fixture `example.com`, chỉ phục vụ mock, không
phải nguồn xu hướng và không được import vào dataset vận hành.

## Cấu hình, import và kiểm thử

Chạy từ `backend/ai-service` (PowerShell):

```powershell
$env:DEBUG = 'false'
.\.venv\Scripts\python.exe scripts/import_styling.py rules app/data/styling_rules.json
.\.venv\Scripts\python.exe scripts/import_styling.py trends app/data/styling_trends.json
# Import file đã biên tập vào đường dẫn riêng:
.\.venv\Scripts\python.exe scripts/import_styling.py rules rules-curated.json --output data/rules.json
.\.venv\Scripts\python.exe scripts/import_styling.py trends trends-curated.json --output data/trends.json
.\.venv\Scripts\python.exe -m unittest discover -s tests -p test_styling.py -v
```

Import validate toàn bộ trước, lọc trend hết hạn, ghi file tạm + atomic replace.
Lỗi không ghi đè file cũ. Rule ngoài lỗi fallback về bundled rules; trend lỗi tắt
trend. Loader đọc file mỗi styling request để cập nhật không cần sửa worker.

Environment tùy chọn:

```dotenv
STYLING_RULES_PATH=data/rules.json
STYLING_TRENDS_PATH=data/trends.json
STYLING_MAX_OUTFITS=3
STYLING_BEAM_WIDTH=24
```

Giữ provider/env hiện hành: Gemini/Jina/Qdrant. Inventory ưu tiên
`PRODUCT_SUPABASE_URL` + `PRODUCT_SUPABASE_KEY` hoặc
`PRODUCT_SUPABASE_SERVICE_ROLE_KEY` (server only). Nếu không có, dùng
`PRODUCT_SERVICE_URL` qua public detail đã lọc active/category ở ProductModel,
concurrency 6 và tối đa 27 ID. Không thêm API key mới cho trend.

Giới hạn runtime: Vision ≤8s, retrieval tổng ≤23s (embedding ≤10s,
Qdrant ≤4s, inventory batch ≤4s/call), response ≤6s. Context cũ tối đa 15s:
trần lý thuyết styling 52s trước chi phí nhỏ, dưới Gateway 60s. Upstream timeout
trả thông báo chưa xác minh, không trả cards chưa kiểm tra. Không gửi ảnh sang Jina.

Chạy từ repo root:

```powershell
node --test frontend/tests/*.test.js
node --test backend/chat-service/tests/styling-history.test.js
npm --prefix frontend run build
npm --prefix frontend run lint
```

Live chỉ đọc, không memory write và không sửa DB/Qdrant:

```powershell
.\.venv\Scripts\python.exe scripts/check_styling_live.py --message 'Phối bộ công sở thanh lịch' --followup 'Giữ áo, thay chân váy khác'
.\.venv\Scripts\python.exe scripts/check_styling_live.py --message 'Phối với áo trong ảnh để đi làm' --image 'C:/anh/ao.jpg'
.\.venv\Scripts\python.exe scripts/check_styling_live.py --message 'Phối áo với chân váy này' --anchor-id '<ID thật>'
```

## Demo và bằng chứng

1. **Ảnh khách:** gửi ảnh áo kem + “Phối với áo trong ảnh để đi làm”. Anchor source
   customer, ID null; cards là quần/váy kho, tổng không tính áo khách.
2. **Sản phẩm SELENE:** mở chi tiết chân váy hoặc reply vào card, hỏi “Áo nào phối
   với chân váy này?”. Frontend truyền ID, kiểm tra lại rồi giữ làm anchor.
3. **Điều chỉnh:** từ một bộ, “Giữ áo, thay chân váy khác”; so ID áo trước/sau và
   ID váy phải khác. “Phối với quần” giữ anchor, đổi vai trò món bổ sung.
4. **Cá nhân hóa:** “Phối bộ công sở màu trung tính dưới 800 nghìn”. Không có bộ
   đạt tổng giá thì trả thiếu, không nới budget. Thử mức giá phù hợp kho để xem bộ.
5. **Trend:** chạy `TrendTests` để demo record còn hạn/hết hạn, không khớp kho và
   xung đột yêu cầu. Demo trend **thật** cần file được người biên tập xác minh;
   import file đó bằng lệnh trên. Dataset mặc định chưa tuyên bố trend hiện tại.
6. **Kho thiếu:** chạy `InventoryTests` cho inactive, category inactive, zero stock,
   màu có ở size khác. Không cần và không được đổi stock production để demo.

Kết quả đã chạy trong phiên triển khai:

- 75 Python tests pass; 13 frontend/helper tests pass (9 styling + 4 voucher cũ);
  2 Chat Service model tests pass, mock lưu/đọc lại đúng envelope và plain text.
- Build frontend thành công; cảnh báo bundle >500 KB.
- Lint toàn frontend: 44 errors, 5 warnings. Hai lỗi ở Chatbot (`endBotSession`,
  `hasPendingHandoff`) đã đối chiếu bằng lint nội dung `git show HEAD:...` và tồn
  tại từ commit gốc. Không sửa CSKH/admin và các lỗi ngoài phạm vi.
- Live text (Gemini + Jina + Qdrant + Supabase): 3 bộ, tổng 1.398–1.598 triệu;
  follow-up giữ ID áo `623821232553030857`, thay váy bằng các ID khác, 7.88/8.39s.
- Live ảnh từ ảnh catalog dùng làm input test (không giả là ảnh khách thực):
  Gemini nhận áo trắng/kem, source customer/ID null, 3 bộ bổ sung giá
  649k/849k/1.549 triệu; lượt đổi bộ giữ mô tả áo, ID món phối thay đổi;
  thời gian 10.64/5.16s. Không hardcode các ID này trong logic.
- Live dưới 800k không có bộ đủ món trong tập ứng viên; trả thiếu chính xác.
- Đã gặp một lần timeout upstream và một lần Gemini nhận nhầm loại món trong
  ảnh nhiều trang phục; có fallback và thêm kiểm tra mâu thuẫn loại anchor.

## Giới hạn thực tế

- Chưa kiểm thử thao tác trình duyệt/mobile và lưu/reload qua **DB chat thật**;
  đã kiểm tra build, helper và model mock. Không ghi tin nhắn thử vào lịch sử thật.
- Trend vận hành đang rỗng; chỉ cơ chế import/matching/expiry được kiểm thử mock.
- Vision có thể sai; confidence do model báo không phải xác suất đã hiệu chuẩn.
  Mâu thuẫn type/ảnh mơ hồ hỏi lại; không có mô hình vision phụ.
- Metadata catalogue dạng text có thể thiếu hoặc chứa mô tả món phối kèm;
  thuộc tính suy ra dùng để xếp hạng, không suy ra số đo/chất liệu chính xác từ ảnh.
- Retrieval có giới hạn; không có kết quả nghĩa là chưa tìm được trong ứng viên,
  không phải đã quét hết kho. Stock chỉ là ảnh chụp tại thời điểm kiểm tra.
- Ảnh chờ chọn mục đích chỉ giữ trong memory UI; reload ngay trước khi chọn cần
  gửi lại ảnh. Sau khi phân tích thành công, mô tả anchor lưu trong styling state.
- Bộ đang lưu là snapshot lịch sử; lượt tư vấn tiếp theo revalidate giá/tồn.
