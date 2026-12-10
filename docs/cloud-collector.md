# मोबाइल से MP Tenders क्लाउड ब्राउज़र

संग्रह GitHub Codespaces में Chromium और Playwright से चलता है। उसी ब्राउज़र में पोर्टल का Search या CAPTCHA पूरा करें। टेंडर की सूची, विवरण, Corrigendum और विभागवार गिनती सहेजने के लिए PC चालू रखना ज़रूरी नहीं है।

## पहली बार

1. GitHub खाते में Codespaces की बची compute और storage सीमा देखें। खाते पर भुगतान चालू है तो बजट की **Stop usage** सेटिंग जाँचें।
2. [MP Tenders के लिए Codespace बनाएँ](https://github.com/codespaces/new/esign2015/mp-tenders)। Branch **main**, configuration **MP Tenders cloud browser** और उपलब्ध सबसे छोटी मशीन चुनें। GitHub जो repository permissions दिखाए, वे workbook सहेजने और import व निजी Telegram सूचना के workflows शुरू करने के लिए हैं।
3. Codespace तैयार होने पर **Ports → 6080 → Open in Browser** खोलें। पोर्ट की visibility **Private** रखें। Desktop viewer में **Connect** दबाएँ। desktop-lite का आरंभिक VNC password `vscode` है। GitHub निजी पोर्ट खोलने से पहले आपके खाते की पहचान जाँचता है।
4. पोर्टल के पेज पर CAPTCHA आए तो मोबाइल पर उसे भरें और **Search** दबाएँ। उपलब्ध परिणाम आने पर collector अपने आप शुरू होगा। अगला चरण आने पर उसी निजी Telegram chat में लिंक आएगा। सत्र टूटे तो उसी Codespace को दोबारा खोलें। सहेजे रिकॉर्ड उसके स्थानीय डेटाबेस में रहते हैं।
5. संग्रह के अंत में Excel बनती है और **Daily portal workbook import** workflow को भेजी जाती है। [Import की स्थिति](https://github.com/esign2015/mp-tenders/actions/workflows/collector-import.yml) देखें। अधूरी सूची पुरानी सत्यापित सूची की जगह नहीं लेती। Excel और log Codespace के `~/.local/share/mp-tenders/` में भी रहते हैं।

## रोज़ शाम अपने आप शुरू करना

शाम **7:05 बजे IST** का GitHub Actions schedule तैयार है। GitHub scheduled run शुरू करने में देर कर सकता है। पहली बार बनाए गए Codespace का वास्तविक नाम repository Actions variable `MP_TENDER_CODESPACE` में रखें। केवल इस repository के Codespace को start करने की अनुमति वाला GitHub token Actions secret `MP_CODESPACE_START_TOKEN` में रखें। Secret को चैट या किसी फ़ाइल में न डालें। ये settings न देने पर मोबाइल से Codespace खोलने पर भी संग्रह शुरू होता है।

Codespace चलते समय compute और बंद रहने पर भी उसके storage की गणना होती है। यदि GitHub उसे निष्क्रियता या quota के कारण रोक देता है तो खुला portal session समाप्त हो सकता है। दोबारा शुरू करने पर नया CAPTCHA माँगा जा सकता है।
