// Avyaan_Customer_Hub -> Extensions -> Apps Script में पेस्ट करें और Web App के रूप में Deploy करें।
function doGet(e) {
  var action = (e.parameter && e.parameter.action) || "";
  var phone = (e.parameter && e.parameter.phone) || "";
  var sheet = SpreadsheetApp.getActiveSpreadsheet().getSheetByName("Customers");
  if (action === "check" && phone) {
    var data = sheet.getRange("C2:C").getValues().flat().map(String);
    var exists = data.indexOf(String(phone).trim()) !== -1;
    return ContentService.createTextOutput(JSON.stringify({ exists: exists }))
      .setMimeType(ContentService.MimeType.JSON);
  }
  return ContentService.createTextOutput(JSON.stringify({ status: "ok" }))
    .setMimeType(ContentService.MimeType.JSON);
}

function doPost(e) {
  var body = JSON.parse(e.postData.contents);
  var sheet = SpreadsheetApp.getActiveSpreadsheet().getSheetByName("Customers");
  sheet.appendRow([
    body.date || "",
    body.name || "",
    body.phone || "",
    body.address || "",
    body.service || "",
    body.category || "New Customer",
    body.status || "Welcomed"
  ]);
  return ContentService.createTextOutput(JSON.stringify({ status: "appended" }))
    .setMimeType(ContentService.MimeType.JSON);
}
