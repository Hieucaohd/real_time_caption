# Giải thích cấu hình mặc định trước khi build

Chỉnh [defaults.json](defaults.json) để đặt giá trị ban đầu cho người dùng cuối. File này được đóng gói vào EXE web và native. Nó không phải file `settings.json` lưu lựa chọn cá nhân khi ứng dụng đang chạy.

Các giá trị “Mặc định” dưới đây tương ứng với file hiện tại. Trong bảng, tên như `settings.chat_max_lines` nghĩa là khóa `chat_max_lines` bên trong nhóm `settings`.

## Cách áp dụng

1. Sửa các giá trị cần thay đổi trong `config/defaults.json`.
2. Chạy từ thư mục gốc dự án:

   ```powershell
   .venv\Scripts\python.exe -m caption.defaults
   ```

3. Commit thay đổi rồi chạy `build_web_exe.bat`. Build kiểm tra cấu hình và đóng gói đúng file của commit được gắn tag.
4. Để xem trải nghiệm người dùng mới, chạy EXE với `--data-dir` trỏ tới một thư mục trống. Không cần xóa dữ liệu đang dùng.

Ví dụ kiểm tra một bản đã build, thay tên EXE bằng phiên bản thực tế:

```powershell
.\dist\RealTimeCaptionWeb-v1.2.3.exe --data-dir D:\rtc-test-defaults
```

Ứng dụng ưu tiên lựa chọn đã lưu trong `settings.json` hoặc database. Mặc định chỉ điền vào những trường chưa có. Các tùy chọn giao diện như tab mở đầu lấy mặc định lúc mở giao diện.

Khi chạy từ source, khởi động lại backend sau khi sửa file. Chỉ refresh Chrome không làm backend đọc lại cấu hình. Với EXE, cần build lại: app đọc file bên trong bundle, không lấy `config/defaults.json` từ thư mục dữ liệu `RTC_DATA_DIR`.

## Quy tắc giá trị

- `true` / `false`: bật / tắt; không đặt trong dấu nháy.
- `null`: không đặt trong dấu nháy. Chỉ được dùng ở các trường cho phép kế thừa hoặc giữ nguyên trạng thái.
- `""`: chuỗi rỗng; không đồng nghĩa với `null`. Ví dụ tên prompt rỗng chọn mẫu mới nhất, còn `null` ở một số nhóm kế thừa lựa chọn Chat.
- Giữ nguyên tên nhóm và tên khóa. JSON không hỗ trợ comment, dấu phẩy cuối hay khóa trùng nhau.
- Các giới hạn số trong bảng là giới hạn được kiểm tra trong `caption/defaults.py`, trừ nơi ghi rõ là quy ước sử dụng. Kiểm tra cấu hình không xác nhận thiết bị, quyền micro, gói ngôn ngữ, API key hoặc khả năng của máy người dùng.
- API key trong file này sẽ đi theo bản phát hành. Để trống các khóa riêng và mã tab của máy phát triển.

| Config | Mặc định | Giá trị và ý nghĩa |
| --- | --- | --- |
| `schema_version` | `1` | Phiên bản cấu trúc file. Hiện chỉ chấp nhận số nguyên `1`; không phải version EXE hoặc Git tag. |

### Quy ước Power dùng chung

| Giá trị | Ý nghĩa |
| --- | --- |
| `-1` | Giữ nguyên mức hiện tại của tab ChatGPT; app không đổi Power. |
| `0` | Instant. |
| `1` | Medium. |
| `2` | High. |

Đây là giá trị app dùng để điều khiển giao diện ChatGPT. Tùy chọn thực tế vẫn phụ thuộc tab và model đang mở. `null`, ở nơi được cho phép, nghĩa là kế thừa một cài đặt khác; không đồng nghĩa với `-1`.

## Settings

### Nguồn transcript và native app

| Config | Mặc định | Giá trị và ý nghĩa |
| --- | --- | --- |
| `settings.chatgpt_plan` | `""` | Gói người dùng khai báo trong web Settings. Bỏ trống để hỏi khi mở app. `"free"` tắt file và ảnh trong các lượt gửi từ web, đồng thời giới hạn 10 lượt gửi qua app cho mỗi tab Chrome. |
| `settings.chatgpt_login_status` | `""` | Khóa được giữ để tương thích với file config cũ. Để trống khi build. App lưu trạng thái dựa trên lần kiểm tra Chrome khi thiết lập lần đầu hoặc khi bấm **Kiểm tra trên Chrome** trong Settings. Chỉ trạng thái đã xác nhận đăng nhập mới bật các thao tác ChatGPT. |
| `settings.web_language` | `"vi"` | Ngôn ngữ giao diện web mặc định. Chọn `"vi"` (Tiếng Việt) hoặc `"en"` (English). Người dùng có thể đổi trong cài đặt chung. |
| `settings.web_capture_source` | `"chatgpt"` | `"windows"` đọc Windows Live Captions. `"chatgpt"` đọc chữ từ micro Dictate trong tab ChatGPT riêng sau khi xác nhận đăng nhập. |
| `settings.device_label` | `""` | Chuỗi tên thiết bị/nguồn được chọn ở native app. Rỗng để app chọn theo danh sách thiết bị có sẵn. Không chọn micro Chrome hay thay `web_capture_source`. |
| `settings.model` | `"small.en"` | Model Whisper của native khi thu âm trực tiếp. Các lựa chọn có sẵn gồm `tiny.en`, `base.en`, `small.en`, `medium.en`, `distil-large-v3`, `large-v3-turbo`; còn có thể nhập tên model phù hợp. Không ảnh hưởng Windows Live Captions hoặc ChatGPT Dictate. Bộ kiểm tra chỉ kiểm tra đây là chuỗi. |
| `settings.compute` | `"auto"` | Thiết bị chạy Whisper ở native. Giao diện hỗ trợ `"auto"`, `"cuda"`, `"cpu"`. Khả năng dùng CUDA phụ thuộc máy và thư viện cài đặt. Không chọn thiết bị cho Chrome Translator. |
| `settings.always_on_top` | `false` | Giữ cửa sổ chính của native nổi trên các ứng dụng khác. Không điều khiển tab Chrome hay popup Chat realtime. |
| `settings.transcript_export_max_lines` | `0` | Số dòng mặc định khi tải transcript trên web và native. Nhập số nguyên từ 0 đến 1.000.000. `0` tải toàn bộ. |

### Popup transcript

Nhóm `overlay_*` dành cho cửa sổ phụ đề của native và popup transcript trên web. Popup transcript dùng được với cả Windows Live Captions và ChatGPT · Micro. Các khóa này điều chỉnh cửa sổ do app mở.

| Config | Mặc định | Giá trị và ý nghĩa |
| --- | --- | --- |
| `settings.show_overlay` | `true` | Tự hiển thị overlay khi mở native app. Trên web, popup transcript được mở bằng nút riêng; khóa này không tự mở popup web. |
| `settings.overlay_font_size` | `22` | Số nguyên 8–96. Cỡ chữ Tk của popup transcript, dùng đơn vị point của Tk; không phải cỡ chữ CSS px của popup Chat realtime. |
| `settings.overlay_lines` | `2` | Số nguyên 1–10. Số dòng phụ đề giữ lại để hiển thị trong overlay. Không giới hạn số dòng lưu vào transcript. |
| `settings.overlay_alpha` | `0.82` | Số 0.1–1. Độ đục của cửa sổ khi có nền: `1` hoàn toàn đục, số nhỏ hơn trong suốt hơn. Chế độ chỉ chữ xử lý nền theo cách riêng. |
| `settings.overlay_transparent` | `false` | `true` để hiển thị chữ với nền trong suốt; `false` dùng thanh nền. |
| `settings.overlay_click_through` | `false` | `true` cho chuột đi xuyên qua overlay để tương tác cửa sổ phía sau; `false` để tương tác overlay. |
| `settings.overlay_show_translation` | `false` | Hiện bản dịch bên dưới nguyên văn trong popup transcript của bản web. Bật Auto translate trong tab Translation để nhận bản dịch theo phương thức đang chọn. |
| `settings.overlay_width` | `0` | Chiều rộng theo px. `0` chọn theo kích thước màn hình; dùng số nguyên dương nếu muốn đặt cố định. Bộ kiểm tra hiện chỉ kiểm tra kiểu số nguyên. |
| `settings.overlay_x` | `-1` | Tọa độ X theo px; số âm dùng vị trí ngang tự động, số từ 0 trở lên dùng vị trí chỉ định. |
| `settings.overlay_y` | `-1` | Tọa độ Y theo px; số âm đặt gần đáy màn hình, số từ 0 trở lên dùng vị trí chỉ định. |

### Chat và Summary

| Cấu hình LLM | Mặc định | Ý nghĩa |
| --- | --- | --- |
| `settings.llm_provider` | `"chatgpt"` | Nhà cung cấp chung trên web. `chatgpt` gửi qua tab Chrome. `openrouter`, `cloudflare`, `groq` và `ollama` gửi văn bản qua API. |
| `settings.openrouter_model` | `"nvidia/nemotron-3-ultra-550b-a55b:free"` | ID mô hình khi dùng OpenRouter. Người dùng có thể đổi trong Settings. |
| `settings.cloudflare_account_id` | `""` | Account ID Cloudflare, rỗng hoặc gồm 32 ký tự thập lục phân. Chỉ điền trước khi build nếu bản phát hành dùng cùng tài khoản. |
| `settings.cloudflare_model` | `"@cf/google/gemma-4-26b-a4b-it"` | Model Cloudflare Workers AI mặc định. Người dùng có thể chọn model khác trong Settings. |
| `settings.groq_model` | `"openai/gpt-oss-20b"` | Model Groq Cloud mặc định. Người dùng có thể chọn model khác trong Settings. |
| `settings.ollama_base_url` | `""` | URL máy chủ Ollama dùng chung. Chấp nhận `http://ten-may:11434` hoặc địa chỉ có `/v1`. Để rỗng nếu mỗi thiết bị dùng máy chủ riêng. |
| `settings.ollama_model` | `"qwen3.5:4b-q4_K_M"` | Model Ollama LAN mặc định. Người dùng nhập Base URL của máy chủ và có thể tải danh sách model trong Settings. |

Khi dùng Ollama LAN, app chia prompt dài thành nhiều lượt, giữ ghi chú từ các lượt và tổng hợp thành một câu trả lời.

Trong Chat, Nghiên cứu theo nhánh, Summary, Vocabulary và Chat realtime, mở **Cài đặt nâng cao** để chọn nhà cung cấp và model riêng cho tab. **Dùng Settings chung** khôi phục nhà cung cấp và model chung. Khóa API, Account ID, Base URL và trạng thái đăng nhập được quản lý trong Settings.

Cấu hình nhà cung cấp và model trong **Cài đặt nâng cao** của mỗi tab được lưu theo cuộc hội thoại trong SQLite. Cuộc hội thoại mới dùng Settings chung. Các cấu hình theo tab lưu chung trong phiên bản cũ thiếu thông tin để xác định cuộc hội thoại nên cần chọn lại ở cuộc hội thoại tương ứng. Khóa API OpenRouter, Cloudflare và Groq được lưu trên từng thiết bị. App dùng trạng thái đăng nhập ChatGPT đã kiểm tra trên Chrome.

Tên mẫu prompt là tên file **không có đuôi `.txt`**, ví dụ `"v1 - default"`. `""` chọn mẫu mới nhất. Nếu tên đã chọn không tồn tại, cơ chế tìm mẫu hiện tại cũng quay về mẫu mới nhất; nếu thư mục không có mẫu thì yêu cầu không gửi được.

| Config | Mặc định | Giá trị và ý nghĩa |
| --- | --- | --- |
| `settings.summary_new_chat` | `true` | Bắt đầu cuộc hội thoại ChatGPT mới khi gửi yêu cầu Summary. `false` tiếp tục cuộc hội thoại đang mở trong tab được chọn. |
| `settings.summary_attach_transcript` | `true` | Đính kèm transcript vào yêu cầu Summary. |
| `settings.summary_max_lines` | `0` | Số nguyên 0–1.000.000. Số dòng transcript gần nhất dùng cho Summary khi đính kèm. `0` lấy tất cả. |
| `settings.summary_prompt` | `""` | Tên mẫu trong `prompts/summarize/`. Đây là mẫu Summary thông thường, không phải prompt tóm tắt của Chat realtime. |
| `settings.summary_chatgpt_power` | `-1` | Power cho Summary, theo bảng Power dùng chung. |
| `settings.summary_chatgpt_selected_tab` | `""` | Mã nội bộ của tab ChatGPT dùng cho Summary. Để rỗng trong bản phát hành; mã tab ở máy phát triển không có ý nghĩa trên máy người dùng. |
| `settings.chat_max_lines` | `300` | Số nguyên 0–1.000.000. Số dòng transcript gần nhất đính kèm trong Chat; `0` lấy tất cả. Không đặt giới hạn transcript cho hai luồng tự động của Chat realtime. |
| `settings.chat_prompt` | `""` | Tên mẫu trong `prompts/chat/`; dùng cho Chat và là nguồn kế thừa của prompt hỏi đáp Chat realtime, tạo nhánh. |
| `settings.chat_chatgpt_power` | `-1` | Power mặc định cho Chat; các nhóm khác có thể kế thừa giá trị này. |
| `settings.chat_attach_history` | `false` | Đính kèm lịch sử chat được lưu trong app vào yêu cầu. Không điều khiển việc ChatGPT giữ lịch sử cuộc hội thoại đang mở. |
| `settings.chat_attach_transcript` | `true` | Đính kèm transcript vào yêu cầu Chat. Người dùng có thể đổi trước khi gửi. |
| `settings.chat_new_chat` | `false` | Tạo cuộc hội thoại mới khi gửi Chat nếu bật. Đây không phải nút mở tab thu âm riêng hay cơ chế tạo hai tab Chat realtime. |
| `settings.chatgpt_selected_tab` | `""` | Mã `window.name` nội bộ của tab ChatGPT đã chọn cho Chat; không phải URL. Để rỗng trong bản phát hành để app tìm/chọn tab trên máy người dùng. |
| `settings.chatgpt_selected_tab_title` | `"ChatGPT"` | Nhãn hiển thị của tab. Việc chọn tab dựa trên mã tab đã lưu và danh sách tab đang mở. |
| `settings.chat_screenshot` | `true` | Tự đính kèm ảnh chụp màn hình khi gửi Chat nếu chưa có ảnh đính kèm phù hợp. Là nguồn kế thừa cho cài đặt screenshot của Chat realtime và tạo nhánh. |

### Các trường nghiên cứu cũ trong Settings

Sáu trường sau vẫn còn trong cấu trúc dữ liệu để tương thích. Luồng tạo nhánh web hiện tại dùng nhóm `research` và cài đặt Chat, không đọc các trường này để cấu hình nhánh. Muốn đổi mặc định của chức năng **Nghiên cứu theo nhánh**, sửa nhóm `research` ở phần bên dưới.

| Config | Mặc định | Giá trị và ý nghĩa |
| --- | --- | --- |
| `settings.research_selected_tab` | `""` | Mã tab nghiên cứu của cấu hình cũ; để rỗng. |
| `settings.research_power` | `-1` | Power cũ; bộ kiểm tra vẫn nhận -1–2 nhưng không quyết định Power nhánh web hiện tại. |
| `settings.research_attach_transcript` | `false` | Cờ đính kèm transcript cũ, không phải `research.attach_transcript`. |
| `settings.research_max_lines` | `300` | Giới hạn dòng cũ, số nguyên 0–1.000.000; không phải `research.max_lines`. |
| `settings.research_screenshot` | `false` | Cờ screenshot cũ, không phải `research.screenshot`. |
| `settings.research_instructions` | `""` | Chuỗi chỉ dẫn nghiên cứu cũ. Luồng hiện tại dùng mẫu prompt Chat và câu hỏi của người dùng. |

### Vocabulary và Voca

| Config | Mặc định | Giá trị và ý nghĩa |
| --- | --- | --- |
| `settings.vocab_chatgpt_power` | `-1` | Power khi xử lý từ vựng qua ChatGPT. |
| `settings.vocab_new_chat` | `false` | Tạo cuộc hội thoại ChatGPT mới khi dịch từ trong tab Vocabulary của web app. |
| `settings.vocab_save_voca` | `false` | Tự lưu từ đã dịch từ web app lên Voca nếu đã cấu hình API key. |
| `settings.voca_api_key` | `""` | Khóa kết nối tài khoản Voca. Để người dùng nhập khóa của họ. |
| `settings.voca_collection_id` | `""` | ID collection mặc định khi lưu từ vào Voca. Tab Vocabulary trên web có thể chọn collection riêng cho từng cuộc hội thoại. Giá trị rỗng dùng collection mặc định của Voca. |

### Translation

Trên web có thể chọn Google Translate (`google_web`), Chrome Translator API (`chrome`) hoặc Ollama LAN (`ollama`). Azure, Google Cloud, Gemini và VinAI vẫn có trong cài đặt dùng chung và được ẩn khỏi Settings web.

Nếu người dùng đã lưu phương thức bị ẩn, mở Settings web sẽ hiện lời nhắc chọn phương thức. Chỉ mở hoặc lưu cài đặt không liên quan không tự chuyển engine đó.

| Config | Mặc định | Giá trị và ý nghĩa |
| --- | --- | --- |
| `settings.translation_engine` | `"google_web"` | `ollama` dịch qua API của máy chủ Ollama, dùng `settings.ollama_base_url` và `settings.ollama_model`. Các phương thức khác gồm `google_web`, `chrome`, `azure`, `google`, `gemini` và `vinai`. |
| `settings.translation_google_web_model` | `""` | Mô hình trong menu dịch văn bản trên tab Google Translate. `classic` chọn Classic, `advanced` chọn Advanced, giá trị rỗng dùng lựa chọn của tab. |
| `settings.translation_enabled` | `true` | Bật tự động dịch nội dung mới khi người dùng bắt đầu thu transcript. |
| `settings.translation_partial` | `false` | Cho phép Chrome Translator API và Ollama LAN dịch khi câu chưa chốt. `google_web` luôn đồng bộ phần chữ đang nói khi chạy tự động. |
| `settings.translation_auto_scroll` | `true` | Tự cuộn phần Translation xuống cuối trên web và chọn dòng mới nhất trên native. |
| `settings.translation_view` | `"history"` | `history`: xem theo từng câu/lịch sử. `parallel`: đọc đoạn nguyên văn và bản dịch song song. Với engine `google_web`, giao diện luôn dùng `parallel`. |
| `settings.translation_batch_size` | `1` | Số nguyên 1–50. Số câu đã chốt gom thành một nhóm dịch. `google_web` và `ollama` xử lý riêng theo luồng realtime. |
| `settings.translation_batch_timeout` | `5.0` | Số giây 0.1–300. Thời gian chờ tối đa để gửi nhóm chưa đủ số câu, tính từ khi bắt đầu nhóm. `google_web` và `ollama` xử lý riêng theo luồng realtime. |
| `settings.translation_source` | `"en"` | Mã ngôn ngữ nguồn mặc định. Cuộc hội thoại web đã lưu cặp ngôn ngữ dùng giá trị riêng trong SQLite. |
| `settings.translation_target` | `"vi"` | Mã ngôn ngữ đích mặc định, phải khác nguồn. Cuộc hội thoại web mới lấy cặp được lưu gần nhất trong tab Translation. |
| `settings.translation_ollama_prompt` | Prompt dịch sang `{target}` từ `{source}` | Prompt hệ thống cho Ollama, tối đa 4.000 ký tự và cần có cả `{source}` lẫn `{target}`. Transcript được gửi trong tin nhắn riêng, từng đoạn tối đa 240 ký tự, kèm tối đa hai cặp nguyên văn và bản dịch gần nhất làm ngữ cảnh. |
| `settings.translation_azure_key` | `""` | API key Azure Translator; cấu hình đã ẩn trên web. |
| `settings.translation_azure_region` | `""` | Region đi kèm tài nguyên Azure; cấu hình đã ẩn trên web. |
| `settings.translation_google_key` | `""` | API key Google Cloud Translation; không dùng cho tab Google Translate. Đã ẩn trên web. |
| `settings.translation_gemini_key` | `""` | API key Gemini; đã ẩn trên web. |
| `settings.translation_gemini_model` | `"gemini-3.5-flash-lite"` | Chuỗi tên model được gửi cho Gemini khi dùng engine đó. Giá trị mặc định trong code không đảm bảo model tồn tại hoặc tài khoản có quyền dùng; cần tên được nhà cung cấp/tài khoản hỗ trợ. Đã ẩn trên web. |
| `settings.translation_gemini_prompt` | Prompt dịch có `{source}`, `{target}`, `{text}` | Nội dung prompt Gemini. `{text}` là phần văn bản cần dịch; `{source}` và `{target}` là ngôn ngữ. Giữ `{text}` để engine đưa nội dung vào. File hiện yêu cầu chỉ trả bản dịch, giữ tên riêng, số và thuật ngữ chính xác. Đã ẩn trên web. |
| `settings.translation_device` | `"cpu"` | `cpu`, `cuda` hoặc `auto` cho VinAI offline. Không đổi thiết bị chạy Chrome Translator. Đã ẩn trên web. |

| Mã | Ngôn ngữ |
| --- | --- |
| `en` | Tiếng Anh |
| `vi` | Tiếng Việt |
| `ja` | Tiếng Nhật |
| `ko` | Tiếng Hàn |
| `zh` | Tiếng Trung |
| `fr` | Tiếng Pháp |
| `de` | Tiếng Đức |
| `es` | Tiếng Tây Ban Nha |

Các mã trên được app chấp nhận; từng engine còn có giới hạn riêng. VinAI hiện được tích hợp cho chiều `en` → `vi`. Bản web EXE mặc định không kèm thư viện VinAI, trừ khi build với tùy chọn bổ sung dịch offline.

## Chat realtime

Nhóm này đặt giá trị ban đầu cho tab **Hỏi đáp trực tiếp**. Khi bấm **Lưu cài đặt**, app lưu cho cuộc hội thoại hiện tại và dùng bộ đó để khởi tạo các cuộc hội thoại được tạo tiếp theo trên web. Popup đọc hai lựa chọn tự cuộn đã lưu khi mở. Giá trị chung từ bản cũ (`realtime_chat.auto_scroll` hoặc `web.realtime_auto_scroll`) được áp dụng cho mỗi cột chưa có lựa chọn riêng. App tự quản lý hai tab ChatGPT và chỉ gửi lượt tự động khi có transcript mới. Cỡ chữ, độ trong suốt và kích thước cửa sổ nằm trong nhóm `realtime_popup`. Giá trị `"realtime"` của `web.initial_tab` chọn **Hỏi đáp trực tiếp** khi tải giao diện chính.

Khi đổi nhà cung cấp hoặc model sau lần chạy đầu tiên, app lưu mốc bản ghi tại thời điểm đổi. Lượt gửi đầu tiên của mỗi luồng đính kèm tối đa 50 ký tự cuối trước mốc đó làm ngữ cảnh. Luồng tự động chờ bản ghi mới, còn câu hỏi gửi tay có thể dùng ngữ cảnh này ngay. Dừng rồi bắt đầu lại với cùng model sẽ tiếp tục từ mốc đã lưu.

| Config | Mặc định | Giá trị và ý nghĩa |
| --- | --- | --- |
| `realtime_chat.interval` | `60` | Số nguyên 5–3600 giây. Chu kỳ cập nhật tự động cho gợi ý và tóm tắt. Riêng tóm tắt dùng Ollama gửi sớm khi có đủ 8.000 ký tự bản ghi mới, hoặc gửi phần đang có khi tới chu kỳ. |
| `realtime_chat.chat_auto_scroll` | `true` | Tự cuộn cột hỏi đáp xuống cuối khi có câu hỏi hoặc câu trả lời mới. |
| `realtime_chat.summary_auto_scroll` | `true` | Tự cuộn cột tóm tắt xuống cuối khi có nội dung mới. |
| `realtime_chat.upload_timeout_seconds` | `600` | Số nguyên 30–1800 giây. Tổng thời gian chờ file/ảnh xuất hiện và ChatGPT sẵn sàng gửi trong Chat realtime, mặc định 10 phút. App cập nhật trạng thái chờ mỗi 5 giây và cho phép Stop. Áp dụng trực tiếp từ bản build cho cả hội thoại đã lưu; không đổi thời gian chờ câu trả lời hoặc timeout của Chat thường. |
| `realtime_chat.prompt` | `null` | Tên mẫu trong `prompts/chat/` dành cho câu hỏi/action người dùng gửi. `null` kế thừa `settings.chat_prompt`; `""` chọn mẫu mới nhất. Không phải prompt sinh danh sách gợi ý. |
| `realtime_chat.power` | `-1` | Power của lượt lấy gợi ý tự động. Chọn số nguyên -1–2, hoặc `null` để kế thừa `settings.chat_chatgpt_power`. |
| `realtime_chat.reply_power` | `-1` | Power khi người dùng bấm gợi ý hoặc gửi câu hỏi. Chọn số nguyên -1–2. Hội thoại cũ dùng mặc định này cho đến khi có cài đặt Hỏi đáp riêng. |
| `realtime_chat.summary_power` | `-1` | Chọn số nguyên -1–2 để đặt riêng mức cho tab tóm tắt. `null` kế thừa Power Gợi ý khi chưa lưu mức riêng. |
| `realtime_chat.screenshot` | `null` | `null` kế thừa `settings.chat_screenshot`; hoặc `true`/`false`. Dùng khi người dùng gửi câu hỏi/action, không chụp ảnh ở mỗi lượt tự động sinh gợi ý/tóm tắt. |
| `realtime_chat.actions_template_name` | `""` | Tên hiển thị của mẫu Gợi ý hành động đi kèm bản build, tối đa 200 ký tự. Để trống sẽ hiện **Mặc định**. Nội dung lấy từ `actions_prompt`. |
| `realtime_chat.actions_prompt` | Prompt gợi ý JSON trong file | Chuỗi có 1–200.000 ký tự sau khi bỏ khoảng trắng đầu/cuối. Nội dung chỉ dẫn tạo danh sách nút hành động; phải giữ cấu trúc JSON như ví dụ dưới đây. App tự nối transcript mới vào cuối. |
| `realtime_chat.summary_template_name` | `""` | Tên hiển thị của mẫu Tóm tắt đi kèm bản build, tối đa 200 ký tự. Để trống sẽ hiện **Mặc định**. Nội dung lấy từ `summary_prompt`. |
| `realtime_chat.summary_prompt` | Prompt tóm tắt tiếng Việt trong file | Chuỗi có 1–200.000 ký tự sau khi bỏ khoảng trắng đầu/cuối. Tóm tắt phần mới, nêu ý chính/quyết định/việc cần làm; app tự nối transcript mới. Không phải tên file trong `prompts/summarize/`. |

Cấu trúc phản hồi cần yêu cầu trong `actions_prompt`:

```json
{
  "actions": [
    {
      "label": "Hỏi lại thời hạn",
      "prompt": "Soạn câu hỏi để làm rõ thời hạn của công việc vừa được nhắc đến."
    }
  ]
}
```

Prompt mặc định yêu cầu 0–6 gợi ý, mỗi `label` dài 1–80 ký tự, mỗi `prompt` dài 1–4.000 ký tự, chỉ trả một khối mã JSON. App còn thêm lời nhắc định dạng sau transcript. Có thể đổi nội dung/hướng gợi ý nhưng không đổi tên `actions`, `label`, `prompt` hoặc yêu cầu thực hiện action ngay trong lượt sinh gợi ý.

## Nghiên cứu theo nhánh

Các trường `null` không ghi đè cài đặt mà giao diện tạo node lấy từ Chat. Cài đặt tạo nhánh đã được người dùng lưu trong database tiếp tục ưu tiên hơn file này.

| Config | Mặc định | Giá trị và ý nghĩa |
| --- | --- | --- |
| `research.prompt` | `null` | Kế thừa `settings.chat_prompt`; hoặc tên mẫu Chat không có đuôi `.txt`. Chuỗi rỗng chọn mẫu mới nhất. |
| `research.power` | `null` | Kế thừa `settings.chat_chatgpt_power`; hoặc số nguyên -1–2. |
| `research.attach_transcript` | `null` | Trong giao diện tạo nhánh, kế thừa lựa chọn đính kèm transcript hiện tại của tab Chat, kể cả lựa chọn chưa lưu. Có thể đặt `true`/`false`. API tạo nhánh gọi trực tiếp không truyền trường này vẫn có fallback không đính kèm, nếu chưa có mặc định đã lưu/đặt rõ. |
| `research.attach_history` | `null` | Kế thừa `settings.chat_attach_history`; hoặc `true`/`false`. Đính kèm lịch sử Chat của app; ngữ cảnh tổ tiên dùng trường riêng bên dưới. |
| `research.max_lines` | `null` | Kế thừa `settings.chat_max_lines`; hoặc số nguyên 0–1.000.000. Giới hạn dòng transcript khi đính kèm; `0` lấy tất cả. Không giới hạn số node tổ tiên. |
| `research.screenshot` | `null` | Kế thừa `settings.chat_screenshot`; hoặc `true`/`false` để đặt riêng screenshot cho nhánh. |
| `research.new_chat` | `false` | Trường tương thích với cơ chế cũ tạo cuộc hội thoại mới. Giao diện tạo node hiện đặt lại trường này thành `false` và điều khiển mở tab bằng `tab_mode`. Giữ `false`, dùng `tab_mode` cho hành vi mong muốn. |
| `research.ancestor_depth` | `0` | Số nguyên -1–10.000. `0`: không đính kèm tổ tiên. `1`: cặp hỏi–đáp của node cha. `2`: cha và ông. `-1`: toàn bộ chuỗi tổ tiên. Nếu cây ngắn hơn giá trị đã đặt, giao diện chỉ lấy số cấp thực có. |
| `research.tab_mode` | `"existing"` | `existing`: dùng tab ChatGPT được chọn. `new`: mở tab ChatGPT mới rồi chọn tab đó. `branch`: tạo nhánh ChatGPT từ response của node cha, cần URL cuộc hội thoại và thứ tự response hợp lệ. |
| `research.batch_questions` | `false` | Bật sẵn **Tạo nhiều nhánh** để mỗi dòng nhập là một câu hỏi. Người dùng có thể đổi và lưu trong hộp tạo nhánh con. |

## Popup Chat realtime

Áp dụng cho popup có phần chat, gợi ý và tóm tắt. Không thay đổi popup transcript hoặc Windows Live Captions. Popup vẫn do Chrome Document Picture-in-Picture quản lý và nổi trên các ứng dụng khác; không có công tắc bật/tắt luôn nổi trong nhóm này.

| Config | Mặc định | Giá trị và ý nghĩa |
| --- | --- | --- |
| `realtime_popup.opacity` | `100` | Số nguyên 40–100, là phần trăm **độ đục**. `100`: không trong suốt. Giao diện hiển thị “Độ trong suốt” bằng `100 - opacity`; ví dụ `opacity: 70` tương ứng trong suốt 30%. |
| `realtime_popup.font_size` | `16` | Số nguyên 1–32 px. Cỡ chữ nội dung chat/tóm tắt, ô nhập và nút gợi ý; một số tiêu đề, bảng và mã được co giãn theo tỷ lệ. Không phóng to toàn bộ thanh điều khiển. |
| `realtime_popup.width` | `1100` | Số nguyên 200–4096 px. Chiều rộng yêu cầu khi mở cửa sổ mới; Chrome có thể điều chỉnh theo màn hình. Không ép đổi kích thước popup đang mở. |
| `realtime_popup.height` | `760` | Số nguyên 200–4096 px. Chiều cao yêu cầu khi mở cửa sổ mới, cùng quy tắc với `width`. |

Cỡ chữ và độ trong suốt mà người dùng đã lưu được ưu tiên. Việc kéo thay đổi kích thước cửa sổ không ghi lại `width`/`height` vào file mặc định.

## Giao diện web

| Config | Mặc định | Giá trị và ý nghĩa |
| --- | --- | --- |
| `web.theme` | `"dark"` | `light` hoặc `dark`. Áp dụng khi database chưa lưu giao diện người dùng. Popup Chat realtime dùng chung theme này. |
| `web.initial_tab` | `"realtime"` | Tab được chọn khi tải giao diện chính. Các giá trị hợp lệ gồm `transcript`, `chat`, `research`, `summary`, `translation`, `vocab` và `realtime`. Người dùng bấm **Bắt đầu** để chạy phiên hỏi đáp trực tiếp. |
| `web.sidebar_hidden` | `false` | Ban đầu ẩn/hiện danh sách cuộc hội thoại bên trái. Không xóa danh sách hoặc cuộc hội thoại. |
| `web.reading_focus` | `false` | Bật chế độ tập trung đọc khi giao diện chính tải lần đầu. Người dùng có thể bật/tắt tiếp trên giao diện. |
| `web.transcript_auto_scroll` | `true` | Trạng thái tự cuộn ban đầu của transcript ở giao diện chính. Không thay `settings.translation_auto_scroll`. |
| `web.research_show_hidden` | `false` | Bật sẵn **Hiện node đã ẩn** khi mở tab Nghiên cứu theo nhánh. |
| `web.research_view` | `"split"` | Bố cục khi mở tab Nghiên cứu theo nhánh. `split` hiển thị cả hai cột, `graph` mở rộng đồ thị, `answer` mở rộng câu trả lời. |

Ngoại trừ theme được lưu trong database, các mục trên là giá trị khởi tạo giao diện. App không áp lại chúng ở mỗi lần polling để tránh ghi đè thao tác của người dùng.

## Windows Live Captions

| Config | Mặc định | Giá trị và ý nghĩa |
| --- | --- | --- |
| `livecaptions.microphone` | `null` | `null`: không yêu cầu đổi trạng thái micro của Windows. `true`: nhận cả giọng nói từ micro. `false`: tắt lựa chọn nhận micro của Live Captions. Không điều khiển micro Dictate của ChatGPT. |
| `livecaptions.language` | `""` | Chuỗi tên ngôn ngữ đúng như menu Windows, ví dụ `"English (United States)"`. Rỗng giữ ngôn ngữ hiện tại. Không dùng mã `en`/`vi` của nhóm Translation và không tự cài gói ngôn ngữ còn thiếu. |

Cài đặt Live Captions đã lưu trong database được ưu tiên. Khi nguồn thu là Windows, app có thể khôi phục lựa chọn sau khi phát hiện cửa sổ Live Captions mới và Windows sẵn sàng thao tác; đây không phải lệnh áp lại liên tục mỗi khi tạo cuộc hội thoại.

## Đồ thị nghiên cứu

Áp dụng cho các thuộc tính bố cục chưa được lưu của từng cây. Các node, vị trí, mức zoom và lựa chọn đã lưu của cây không bị reset khi đổi mặc định.

| Config | Mặc định | Giá trị và ý nghĩa |
| --- | --- | --- |
| `research_graph.snap` | `true` | Bám lưới khi kéo node. |
| `research_graph.wheel_zoom` | `true` | Dùng lăn chuột để zoom. Khi tắt, thao tác lăn dùng để di chuyển khung nhìn theo cơ chế của đồ thị. |
| `research_graph.mode` | `"select"` | `select`: công cụ chọn/kéo node. `hand`: công cụ bàn tay để kéo khung nhìn. |
| `research_graph.move_subtree` | `false` | Khi bật, kéo node sẽ kéo theo các node con trong nhánh. |

## Ví dụ chỉnh một bộ mặc định cho web

Đây là các giá trị cần thay trong file đầy đủ, **không phải file thay thế**. Những nhóm/khóa khác phải được giữ lại:

```json
{
  "settings": {
    "web_capture_source": "chatgpt",
    "translation_engine": "chrome",
    "translation_source": "en",
    "translation_target": "vi",
    "translation_partial": true
  },
  "realtime_chat": {
    "interval": 15,
    "chat_auto_scroll": true,
    "summary_auto_scroll": true,
    "power": 0,
    "reply_power": 1,
    "summary_power": 1
  },
  "realtime_popup": {
    "font_size": 12,
    "opacity": 80
  },
  "web": {
    "theme": "dark",
    "initial_tab": "realtime"
  }
}
```

Bộ này mở tab Chat realtime với theme tối, đặt chu kỳ 15 giây, Power Gợi ý Instant và Power Hỏi đáp, Tóm tắt Medium. Popup dùng chữ 12 px và trong suốt 20%. Người dùng cần bấm Start và chuẩn bị quyền micro hoặc gói dịch theo giao diện.

## Khi chỉnh mà chưa thấy thay đổi

| Hiện tượng | Kiểm tra |
| --- | --- |
| Sửa JSON nhưng giao diện vẫn dùng giá trị cũ | Backend đã khởi động lại chưa? Có đang chạy EXE build trước đó không? |
| Bản EXE mới vẫn giữ lựa chọn cũ | `settings.json` hoặc database đã lưu lựa chọn đó. Dùng thư mục dữ liệu trống để kiểm tra mặc định. |
| Đổi `settings.research_power` nhưng nhánh không đổi | Đây là trường cũ. Sửa `research.power` và kiểm tra cài đặt nhánh đã lưu. |
| Đổi `settings.overlay_font_size` nhưng popup Chat realtime không đổi | Sửa `realtime_popup.font_size`. Hai popup dùng hai bộ cài đặt khác nhau. |
| Không thấy Azure/Gemini/VinAI trong Settings web | Các phương thức và trường cấu hình đó đã được ẩn khỏi giao diện web. |
| Đặt tên prompt mà app chọn mẫu khác | Kiểm tra file `.txt` có đúng tên và có được đóng gói trong thư mục prompt tương ứng không. |
| Lệnh kiểm tra báo thiếu/thừa khóa | Giữ đầy đủ cấu trúc theo `schema_version: 1`, không thay cả file bằng đoạn ví dụ rút gọn. |

Các điểm triển khai để đối chiếu khi bổ sung config mới: [bộ đọc và kiểm tra mặc định](../caption/defaults.py), [Settings](../caption/settings.py), [Chat realtime](../web_api/realtime_chat.py), [popup Chat realtime](../web_api/realtime_popup.py), [cài đặt đồ thị và nhánh](../caption/research_store.py).
