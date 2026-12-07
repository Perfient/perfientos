/**
 * Embeddable Customer Support Widget for PerfientOS.
 * Connects visitor chats to the local private Customer Support Agent.
 */
(function() {
  console.log("[PerfientOS App] Customer Support widget initialized.");
  const container = document.createElement("div");
  container.id = "perfient-support-widget";
  container.innerHTML = `
    <div style="position: fixed; bottom: 24px; right: 24px; z-index: 99999;">
      <button id="perfient-chat-toggle" style="background: #0284c7; color: white; border: none; border-radius: 50%; width: 56px; height: 56px; font-size: 24px; cursor: pointer; box-shadow: 0 4px 12px rgba(0,0,0,0.15);">
        🎧
      </button>
    </div>
  `;
  document.body.appendChild(container);
})();
