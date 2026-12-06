const { getOAuthConfig, readJsonBody, sendJson } = require('../../_lib/googleOAuth');

module.exports = async function handler(req, res) {
  if (req.method === 'OPTIONS') {
    res.statusCode = 204;
    res.setHeader('Access-Control-Allow-Origin', '*');
    res.setHeader('Access-Control-Allow-Methods', 'POST, OPTIONS');
    res.setHeader('Access-Control-Allow-Headers', 'Content-Type');
    return res.end();
  }

  if (req.method !== 'POST') {
    return sendJson(res, 405, { detail: 'Method not allowed' });
  }

  const cfg = getOAuthConfig();
  if (!cfg.configured) {
    return sendJson(res, 503, { detail: 'Vercel Google OAuth relay is not configured.' });
  }

  try {
    const body = await readJsonBody(req);
    const refreshToken = String(body.refresh_token || '').trim();
    if (!refreshToken || refreshToken.length > 2048) {
      return sendJson(res, 400, { detail: 'Valid refresh_token is required.' });
    }

    const tokenRes = await fetch('https://oauth2.googleapis.com/token', {
      method: 'POST',
      headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
      body: new URLSearchParams({
        refresh_token: refreshToken,
        client_id: cfg.clientId,
        client_secret: cfg.clientSecret,
        grant_type: 'refresh_token',
      }).toString(),
    });
    const tokenJson = await tokenRes.json();
    if (!tokenRes.ok || !tokenJson.access_token) {
      return sendJson(res, 401, {
        detail: tokenJson.error_description || tokenJson.error || `Refresh failed (HTTP ${tokenRes.status})`,
      });
    }

    const expiresIn = Number(tokenJson.expires_in || 3600);
    return sendJson(res, 200, {
      token: tokenJson.access_token,
      expires_in: expiresIn,
      expiry: new Date(Date.now() + expiresIn * 1000).toISOString(),
    });
  } catch (err) {
    return sendJson(res, 400, { detail: err && err.message ? err.message : 'Invalid refresh request' });
  }
};
