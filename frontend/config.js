// Settings for this copy of the site. Edit before hosting it somewhere.
//
// apiBaseUrl: where the JobConnect API runs. On your own computer (localhost) the local
//   server is used; anywhere else, the API on AWS.
// googleClientId: the Google OAuth "Web application" client ID (ends in
//   .apps.googleusercontent.com). Empty hides sign-in. It is not a secret. Never put the
//   client secret here.
// demoNotice: a line shown under the header on every page; "" shows none. It is empty
//   because the jobs are real MDES postings. If made-up sample jobs are ever shown again,
//   set a notice here and update the job data lines on the About page (js/about.js).
(function () {
  const local = ["localhost", "127.0.0.1"].includes(window.location.hostname);
  window.JOBCONNECT_CONFIG = {
    apiBaseUrl: local
      ? "http://localhost:8000"
      : "https://YOUR-API-ADDRESS",
    googleClientId: "",
    demoNotice: "",
  };
})();
