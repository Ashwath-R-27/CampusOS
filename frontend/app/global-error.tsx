"use client";

export default function GlobalError({
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  return (
    <html lang="en" className="dark">
      <body
        style={{
          margin: 0,
          minHeight: "100vh",
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          backgroundColor: "#090A10",
          color: "#F4F5FA",
          fontFamily: "system-ui, -apple-system, sans-serif",
          padding: "24px",
        }}
      >
        <div
          style={{
            maxWidth: "420px",
            width: "100%",
            backgroundColor: "#131520",
            border: "1px solid #2A2E42",
            borderRadius: "24px",
            padding: "28px",
            textAlign: "center",
          }}
        >
          <h1 style={{ fontSize: "24px", fontWeight: 800, margin: "0 0 8px" }}>
            CampusOS encountered an error
          </h1>
          <p style={{ fontSize: "14px", color: "#9CA3B8", margin: "0 0 20px", lineHeight: 1.5 }}>
            Something unexpected happened while rendering the app. Please reload to recover.
          </p>
          <button
            type="button"
            onClick={reset}
            style={{
              backgroundColor: "#6E8BFF",
              color: "#FFFFFF",
              border: "none",
              borderRadius: "14px",
              padding: "10px 20px",
              fontSize: "14px",
              fontWeight: 700,
              cursor: "pointer",
            }}
          >
            Reload CampusOS
          </button>
        </div>
      </body>
    </html>
  );
}
