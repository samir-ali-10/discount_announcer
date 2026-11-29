/**
 * Free Cloudflare Worker: instant Telegram 👍/👎 UI feedback.
 *
 * Routes:
 *   POST /telegram  — Telegram webhook (answers callbacks immediately)
 *   POST /register  — sync product refs from the announcer job
 *   GET  /export    — pull ratings into GitHub Actions / local store
 *   GET  /health    — uptime check
 *
 * Bindings (wrangler.toml / dashboard):
 *   KV namespace: RATINGS
 *   Secrets: TELEGRAM_BOT_TOKEN, WEBHOOK_SECRET, SYNC_SECRET
 */

const STATE_KEY = "ratings_state_v1";

async function loadState(env) {
  const raw = await env.RATINGS.get(STATE_KEY);
  if (!raw) {
    return { ratings: [], products: {}, ref_to_product: {} };
  }
  try {
    const data = JSON.parse(raw);
    return {
      ratings: Array.isArray(data.ratings) ? data.ratings : [],
      products: data.products && typeof data.products === "object" ? data.products : {},
      ref_to_product:
        data.ref_to_product && typeof data.ref_to_product === "object"
          ? data.ref_to_product
          : {},
    };
  } catch {
    return { ratings: [], products: {}, ref_to_product: {} };
  }
}

async function saveState(env, state) {
  await env.RATINGS.put(STATE_KEY, JSON.stringify(state));
}

function json(data, status = 200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { "content-type": "application/json; charset=utf-8" },
  });
}

function unauthorized() {
  return json({ ok: false, error: "unauthorized" }, 401);
}

function bearerOk(request, secret) {
  const auth = request.headers.get("authorization") || "";
  return Boolean(secret) && auth === `Bearer ${secret}`;
}

async function telegramApi(botToken, method, payload) {
  const response = await fetch(`https://api.telegram.org/bot${botToken}/${method}`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(payload),
  });
  return response.json();
}

function parseCallbackData(data) {
  const parts = String(data || "").split(":");
  if (parts.length !== 3 || parts[0] !== "r" || (parts[1] !== "0" && parts[1] !== "1")) {
    return null;
  }
  const rating = parts[1] === "1" ? "up" : "down";
  const ref = (parts[2] || "").trim();
  if (!ref) return null;
  return { rating, ref };
}

function applyRating(state, { productId, rating, userId, username, chatId, messageId }) {
  const product = { ...(state.products[productId] || {}) };
  const ratings = Array.isArray(state.ratings) ? [...state.ratings] : [];
  const idx = ratings.findIndex(
    (row) => row.product_id === productId && Number(row.user_id) === Number(userId)
  );
  const row = {
    product_id: productId,
    rating,
    user_id: Number(userId),
    username: username || null,
    chat_id: String(chatId || ""),
    message_id: messageId ?? null,
    rated_at: new Date().toISOString(),
  };
  for (const key of ["title", "category", "source", "product_url", "image_url", "current_price"]) {
    if (product[key] !== undefined && product[key] !== null && product[key] !== "") {
      row[key] = product[key];
    }
  }
  if (idx === -1) ratings.push(row);
  else ratings[idx] = row;

  let up = 0;
  let down = 0;
  for (const item of ratings) {
    if (item.product_id !== productId) continue;
    if (item.rating === "up") up += 1;
    if (item.rating === "down") down += 1;
  }
  product.product_id = productId;
  product.up = up;
  product.down = down;
  product.score = up - down;
  if (messageId != null) product.last_message_id = messageId;
  if (chatId) product.chat_id = String(chatId);

  state.ratings = ratings;
  state.products[productId] = product;
  return { up, down, product };
}

async function handleTelegram(request, env) {
  const secret = request.headers.get("x-telegram-bot-api-secret-token") || "";
  if (!env.WEBHOOK_SECRET || secret !== env.WEBHOOK_SECRET) {
    return unauthorized();
  }
  if (!env.TELEGRAM_BOT_TOKEN) {
    return json({ ok: false, error: "bot token missing" }, 500);
  }

  let update;
  try {
    update = await request.json();
  } catch {
    return json({ ok: false, error: "bad json" }, 400);
  }

  const callback = update && update.callback_query;
  if (!callback) {
    return json({ ok: true, ignored: true });
  }

  const callbackId = String(callback.id || "");
  const parsed = parseCallbackData(callback.data);
  const fromUser = callback.from || {};
  const message = callback.message || {};
  const chat = message.chat || {};

  const answer = async (text) => {
    if (!callbackId) return;
    await telegramApi(env.TELEGRAM_BOT_TOKEN, "answerCallbackQuery", {
      callback_query_id: callbackId,
      text: String(text).slice(0, 200),
      show_alert: false,
    });
  };

  if (!parsed) {
    await answer("Could not read that rating.");
    return json({ ok: true });
  }

  const state = await loadState(env);
  const productId = state.ref_to_product[parsed.ref];
  if (!productId) {
    // Still answer instantly so the UI never looks broken.
    await answer(parsed.rating === "up" ? "Thanks for the 👍!" : "Thanks for the 👎!");
    return json({ ok: true, pending_meta: true });
  }

  const result = applyRating(state, {
    productId,
    rating: parsed.rating,
    userId: Number(fromUser.id || 0),
    username: fromUser.username || null,
    chatId: chat.id,
    messageId: message.message_id,
  });
  await saveState(env, state);

  const label = parsed.rating === "up" ? "Thanks for the 👍!" : "Thanks for the 👎!";
  await answer(`${label} (${result.up} up / ${result.down} down)`);

  if (chat.id != null && message.message_id != null) {
    await telegramApi(env.TELEGRAM_BOT_TOKEN, "editMessageReplyMarkup", {
      chat_id: chat.id,
      message_id: message.message_id,
      reply_markup: {
        inline_keyboard: [
          [
            { text: `👍 ${result.up}`, callback_data: `r:1:${parsed.ref}` },
            { text: `👎 ${result.down}`, callback_data: `r:0:${parsed.ref}` },
          ],
        ],
      },
    });
  }

  return json({ ok: true, up: result.up, down: result.down });
}

async function handleRegister(request, env) {
  if (!bearerOk(request, env.SYNC_SECRET)) return unauthorized();
  let body;
  try {
    body = await request.json();
  } catch {
    return json({ ok: false, error: "bad json" }, 400);
  }
  const products = Array.isArray(body.products) ? body.products : [];
  const state = await loadState(env);
  let count = 0;
  for (const item of products) {
    if (!item || !item.product_id || !item.ref) continue;
    const productId = String(item.product_id);
    const ref = String(item.ref);
    state.ref_to_product[ref] = productId;
    const current = { ...(state.products[productId] || {}) };
    Object.assign(current, {
      product_id: productId,
      ref,
      title: item.title || current.title || "",
      category: item.category || current.category || "Other",
      source: item.source || current.source || "",
      product_url: item.product_url || current.product_url || "",
      image_url: item.image_url || current.image_url || "",
      chat_id: item.chat_id != null ? String(item.chat_id) : current.chat_id,
      last_message_id:
        item.message_id != null ? item.message_id : current.last_message_id,
      up: Number(current.up || 0),
      down: Number(current.down || 0),
    });
    if (typeof item.current_price === "number" && item.current_price > 0) {
      current.current_price = item.current_price;
    }
    state.products[productId] = current;
    count += 1;
  }
  await saveState(env, state);
  return json({ ok: true, registered: count });
}

async function handleExport(request, env) {
  if (!bearerOk(request, env.SYNC_SECRET)) return unauthorized();
  const state = await loadState(env);
  return json({
    ratings: state.ratings,
    products: state.products,
    ref_to_product: state.ref_to_product,
  });
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const path = url.pathname.replace(/\/+$/, "") || "/";

    if (request.method === "GET" && (path === "/" || path === "/health")) {
      return json({ ok: true, service: "discount-announcer-ratings" });
    }
    if (request.method === "POST" && path.endsWith("/telegram")) {
      return handleTelegram(request, env);
    }
    if (request.method === "POST" && path.endsWith("/register")) {
      return handleRegister(request, env);
    }
    if (request.method === "GET" && path.endsWith("/export")) {
      return handleExport(request, env);
    }
    return json({ ok: false, error: "not found" }, 404);
  },
};
