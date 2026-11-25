const fields = {
  selected_tab: "chatgpt_selected_tab",
  selected_tab_title: "chatgpt_selected_tab_title",
  prompt: "chat_prompt",
  power: "chat_chatgpt_power",
  max_lines: "chat_max_lines",
  attach_transcript: "chat_attach_transcript",
  attach_history: "chat_attach_history",
  screenshot: "chat_screenshot",
  new_chat: "chat_new_chat",
};
const summaryFields = {
  selected_tab: "summary_chatgpt_selected_tab",
  prompt: "summary_prompt",
  power: "summary_chatgpt_power",
  max_lines: "summary_max_lines",
  attach_transcript: "summary_attach_transcript",
  new_chat: "summary_new_chat",
};
const vocabFields = {
  power: "vocab_chatgpt_power",
  new_chat: "vocab_new_chat",
  save_voca: "vocab_save_voca",
};
const defaults = {
  selected_tab: "", selected_tab_title: "", prompt: "", power: -1,
  max_lines: 300, attach_transcript: true, attach_history: false,
  screenshot: true, new_chat: false, save_voca: false,
};
function readPreferences(settings, fieldMap) {
  return Object.fromEntries(Object.entries(fieldMap).map(([key, setting]) =>
    [key, settings[setting] ?? defaults[key]]));
}
function writePreferences(value, fieldMap) {
  return Object.fromEntries(Object.entries(fieldMap).map(([key, setting]) => [setting, value[key]]));
}
export const chatPreferences = settings => readPreferences(settings, fields);
export const savedChatPreferences = value => writePreferences(value, fields);
export const summaryPreferences = settings => readPreferences(settings, summaryFields);
export const savedSummaryPreferences = value => writePreferences(value, summaryFields);
export const vocabPreferences = settings => readPreferences(settings, vocabFields);
export const savedVocabPreferences = value => writePreferences(value, vocabFields);
