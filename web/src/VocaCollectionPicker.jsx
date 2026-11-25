import React, { useEffect, useState } from "react";
import { RefreshCw } from "lucide-react";

function collectionLabel(collection, byId) {
  let depth = 0;
  let parent = byId.get(collection.parent_id);
  while (parent && depth < 5) {
    depth += 1;
    parent = byId.get(parent.parent_id);
  }
  const shared = collection.role && collection.role !== "owner" ? " (chia sẻ)" : "";
  return "\u00a0\u00a0\u00a0".repeat(depth) + collection.name + shared;
}

export default function VocaCollectionPicker({ api, apiKey, collectionId, onChange, saving, perConversation, globalId }) {
  const [items, setItems] = useState([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [reload, setReload] = useState(0);
  useEffect(() => {
    setItems([]);
    setError("");
    setLoading(Boolean(apiKey));
    if (!apiKey) return;
    const request = new AbortController();
    api("/voca/collections", { signal: request.signal })
      .then((collections) => {
        if (!request.signal.aborted) setItems(collections);
      })
      .catch((err) => {
        if (!request.signal.aborted) setError(err.message);
      })
      .finally(() => {
        if (!request.signal.aborted) setLoading(false);
      });
    return () => request.abort();
  }, [api, apiKey, reload]);

  const byId = new Map(items.map((item) => [item.id, item]));
  const globalCollection = byId.get(globalId);
  const value = collectionId === null ? "settings" : collectionId ? `voca:${collectionId}` : "default";
  return (
    <div className="voca-collection">
      <div className="inline">
        <label className="field">
          <span>{perConversation ? "Collection Voca" : "Collection mặc định"}</span>
          <select value={value} disabled={!apiKey || saving} onChange={(e) => {
            const choice = e.target.value;
            onChange(choice === "settings" ? null : choice === "default" ? "" : choice.slice(5));
          }}>
            {perConversation && (
              <option value="settings">Theo Settings{globalCollection ? ` · ${globalCollection.name}` : ""}</option>
            )}
            <option value="default">Mặc định của Voca</option>
            {collectionId && !byId.has(collectionId) && (
              <option value={value}>Collection đã lưu{apiKey && !loading && !error ? " (không có trong danh sách)" : ""}</option>
            )}
            {items.map((item) => (
              <option key={item.id} value={`voca:${item.id}`}>{collectionLabel(item, byId)}</option>
            ))}
          </select>
        </label>
        <button className="button" type="button" aria-label="Tải lại collection Voca" title="Tải lại collection Voca"
          disabled={!apiKey || loading} onClick={() => setReload((count) => count + 1)}>
          <RefreshCw size={16} />
        </button>
      </div>
      <small className="muted" role="status">
        {!apiKey ? (perConversation ? "Thêm Voca API key trong Settings." : "Lưu Voca API key để tải danh sách collection.") :
          loading ? "Đang tải collection…" : error || (perConversation && (
            saving ? "Đang lưu collection…" : "Collection được lưu riêng cho cuộc hội thoại này."
          ))}
      </small>
    </div>
  );
}
