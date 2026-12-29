import { NextRequest } from "next/server";

export const dynamic = "force-dynamic";
export const runtime = "nodejs";
export const maxDuration = 300;

const HOP_BY_HOP_REQUEST_HEADERS = new Set([
  "host",
  "connection",
  "keep-alive",
  "proxy-authenticate",
  "proxy-authorization",
  "te",
  "trailers",
  "transfer-encoding",
  "upgrade",
  "accept-encoding",
  "content-length",
]);

const HOP_BY_HOP_RESPONSE_HEADERS = new Set([
  "connection",
  "keep-alive",
  "proxy-authenticate",
  "proxy-authorization",
  "te",
  "trailers",
  "transfer-encoding",
  "upgrade",
  "content-encoding",
  "set-cookie",
]);

type RouteContext = {
  params: Promise<{ path: string[] }>;
};

async function proxyToBackend(req: NextRequest, context: RouteContext): Promise<Response> {
  const { path } = await context.params;
  if (!Array.isArray(path) || path.some((seg) => seg === ".." || seg === "." || seg.includes("\\"))) {
    return Response.json(
      { detail: { code: "invalid_path", message: "Invalid API path." } },
      { status: 400 }
    );
  }

  const rawBackendUrl = (process.env.BACKEND_URL || "").trim();
  if (!rawBackendUrl && process.env.NODE_ENV === "production") {
    return Response.json(
      {
        detail: {
          code: "backend_unconfigured",
          message: "BACKEND_URL environment variable is not configured on the frontend server.",
        },
      },
      { status: 502 }
    );
  }
  const backendBase = (rawBackendUrl || "http://127.0.0.1:8000").replace(/\/+$/, "");
  const encodedPath = path.map((seg) => encodeURIComponent(seg)).join("/");
  const targetUrl = `${backendBase}/api/${encodedPath}${req.nextUrl.search}`;

  const forwardHeaders = new Headers();
  req.headers.forEach((value, key) => {
    if (!HOP_BY_HOP_REQUEST_HEADERS.has(key.toLowerCase())) {
      forwardHeaders.set(key, value);
    }
  });

  const method = req.method.toUpperCase();
  const hasBody = method !== "GET" && method !== "HEAD";
  const body = hasBody ? await req.arrayBuffer() : undefined;

  let upstream: Response;
  try {
    upstream = await fetch(targetUrl, {
      method,
      headers: forwardHeaders,
      body: hasBody && body && body.byteLength > 0 ? body : undefined,
      redirect: "manual",
      cache: "no-store",
      signal: req.signal,
    });
  } catch (err) {
    if (err instanceof Error && err.name === "AbortError") {
      return new Response(null, { status: 499 });
    }
    return Response.json(
      {
        detail: {
          code: "backend_unreachable",
          message: "Unable to reach the CampusOS backend API.",
        },
      },
      { status: 502 }
    );
  }

  const responseHeaders = new Headers();
  const wasCompressed = upstream.headers.has("content-encoding");
  upstream.headers.forEach((value, key) => {
    const lower = key.toLowerCase();
    if (HOP_BY_HOP_RESPONSE_HEADERS.has(lower)) return;
    if (wasCompressed && lower === "content-length") return;
    responseHeaders.append(key, value);
  });

  if (typeof upstream.headers.getSetCookie === "function") {
    for (const cookie of upstream.headers.getSetCookie()) {
      responseHeaders.append("set-cookie", cookie);
    }
  } else {
    const singleCookie = upstream.headers.get("set-cookie");
    if (singleCookie) {
      responseHeaders.append("set-cookie", singleCookie);
    }
  }

  const contentType = (upstream.headers.get("content-type") || "").toLowerCase();
  if (contentType.includes("text/event-stream")) {
    responseHeaders.set("cache-control", "no-cache, no-transform");
    responseHeaders.set("x-accel-buffering", "no");
  }

  return new Response(upstream.body, {
    status: upstream.status,
    statusText: upstream.statusText,
    headers: responseHeaders,
  });
}

export async function GET(req: NextRequest, context: RouteContext) {
  return proxyToBackend(req, context);
}

export async function POST(req: NextRequest, context: RouteContext) {
  return proxyToBackend(req, context);
}

export async function PUT(req: NextRequest, context: RouteContext) {
  return proxyToBackend(req, context);
}

export async function PATCH(req: NextRequest, context: RouteContext) {
  return proxyToBackend(req, context);
}

export async function DELETE(req: NextRequest, context: RouteContext) {
  return proxyToBackend(req, context);
}

export async function OPTIONS(req: NextRequest, context: RouteContext) {
  return proxyToBackend(req, context);
}

export async function HEAD(req: NextRequest, context: RouteContext) {
  return proxyToBackend(req, context);
}
