// Live demo settings. APP = the running app's address (Elastic Beanstalk). Change it after a redeploy.
// The deck runs the live buttons only when it is opened from the app server itself: APP + "/present/".
window.LIVE_CONFIG = {
  APP: "http://yeonam-golf-242269.us-east-1.elasticbeanstalk.com",
  LOGIN: { login_id: "manager", pin: "1111" },   // seeded demo account (same as docs/RUN_GUIDE.md)
  PHONE: "010-1234-5678",                        // demo customer seeded by the app (docs/RUN_GUIDE.md)
  PIN: "1234"                                    // demo customer's booking PIN (DEMO_CUSTOMER_PIN)
};
