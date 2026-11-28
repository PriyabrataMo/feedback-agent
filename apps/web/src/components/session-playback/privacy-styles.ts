// The SDK tags hidden fields and blocked elements with data-showbug-hidden (packages/sdk/src/privacy.ts).
const HIDDEN_LABEL = `url("data:image/svg+xml,${encodeURIComponent(
  '<svg xmlns="http://www.w3.org/2000/svg" width="140" height="20"><text x="6" y="14" font-family="system-ui,sans-serif" font-size="12" fill="#374151">Hidden for privacy</text></svg>',
)}")`;
export const PRIVACY_STYLES = [
  `[data-showbug-hidden], [data-showbug-mask] {
    color: transparent !important;
    caret-color: transparent !important;
    background: ${HIDDEN_LABEL} no-repeat 2px center,
      repeating-linear-gradient(135deg, #e5e7eb 0 6px, #f3f4f6 6px 12px) !important;
    min-height: 20px;
    border-radius: 4px;
  }`,
  `[data-showbug-hidden]::placeholder { color: transparent !important; }`,
];
