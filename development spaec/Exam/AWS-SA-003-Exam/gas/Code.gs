/**
 * AWS SAA-C03 Practice Exam (GAS web app)
 * Serves the single-file exam app (index.html).
 * Same serving pattern as Kube 101 / product-on-shelf: IFRAME-sandboxed
 * HtmlService, viewport meta added here because tags inside the file
 * don't reach the top window.
 */
function doGet() {
  return HtmlService.createHtmlOutputFromFile('index')
    .setTitle('AWS SAA-C03 Practice Exam')
    .addMetaTag('viewport', 'width=device-width, initial-scale=1')
    .setXFrameOptionsMode(HtmlService.XFrameOptionsMode.ALLOWALL);
}
