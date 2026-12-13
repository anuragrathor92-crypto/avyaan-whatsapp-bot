# Avyaan Technology — WhatsApp Cloud API ऑटोमेशन गाइड

यह पैकेज **Avyaan Technology** के लिए 24x7 फ्री WhatsApp ऑटोमेशन सेटअप है।

## शामिल फाइलें
- `app.py`: Meta WhatsApp Cloud API Webhook, ऑटो-वेलकम + ग्रुप लिंक, दैनिक योजना/जॉब बॉट (`/run-daily-bot`), और त्योहार बॉट (`/run-festival-bot`)।
- `sheets_helper.py`: `Avyaan_Customer_Hub` Google Sheet में नए ग्राहकों का डेटा सेव करने का मॉड्यूल।
- `festivals.json`: प्रमुख त्योहारों के हिंदी संदेश।
- `requirements.txt` और `Procfile`: Render.com / Railway पर फ्री होस्टिंग के लिए।

## सेटअप के 3 आसान चरण
1. **Google Service Account**: Google Cloud Console से Service Account की JSON key बनाएं और `Avyaan_Customer_Hub` शीट को उस Service Account ईमेल के साथ **Editor** के रूप में Share करें।
2. **Render.com पर फ्री होस्ट करें**: इस फोल्डर को GitHub पर डालकर Render पर Web Service बनाएं और `.env.example` के सभी वेरिएबल्स (Meta Token, Phone Number ID, `SPREADSHEET_ID=1N7jgoebeCk68d6Eg-YklPShwZ5bWPwlJkK69hW1oF5E`, `GOOGLE_SERVICE_ACCOUNT_JSON`) भर दें।
3. **Webhook और Cron जोड़ें**:
   - Meta Developer Portal → WhatsApp → Configuration में Webhook URL (`https://your-app.onrender.com/webhook`) और `VERIFY_TOKEN` डालें।
   - रोज़ सुबह ऑटो-अपडेट के लिए `cron-job.org` (फ्री) पर `/run-daily-bot` और `/run-festival-bot` का टाइम सेट करें।
