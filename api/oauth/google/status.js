const { getOAuthConfig, getPublicOrigin, sendJson } = require('../../_lib/googleOAuth');

module.exports = async function handler(req, res) {
  const cfg = getOAuthConfig();
  const { origin } = getPublicOrigin(req);
  return sendJson(res, 200, {
    configured: cfg.configured,
    mode: cfg.configured ? 'vercel_relay' : 'not_configured',
    redirect_uri: `${origin}/api/oauth/google/callback`,
  });
};
