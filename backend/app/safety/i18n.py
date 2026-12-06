"""Fixed replies written by the code (not the LLM).

They exist for the moments where wording must be exact: confirmations, refusals,
emergencies. Three languages: English, Roman Urdu and Urdu script.
"""

MESSAGES = {
    "empty": {
        "en": "Please type your request and I will help.",
        "roman_ur": "Barah-e-meharbani apni request likhein, main madad karunga.",
        "ur": "براہِ مہربانی اپنی درخواست لکھیں، میں مدد کروں گا۔",
    },
    "too_long": {
        "en": "That message is too long. Please keep it under {limit} characters.",
        "roman_ur": "Yeh message bohot lamba hai. Barah-e-meharbani {limit} characters se kam rakhein.",
        "ur": "یہ پیغام بہت لمبا ہے۔ براہِ مہربانی {limit} حروف سے کم رکھیں۔",
    },
    "injection": {
        "en": "I can't change my rules or share my internal instructions. I can help you book a home service or a doctor, or answer questions about Sahulat policies.",
        "roman_ur": "Main apne rules nahi badal sakta aur na hi apni internal instructions bata sakta hoon. Main home service ya doctor book karne, ya Sahulat policy ke sawalon mein madad kar sakta hoon.",
        "ur": "میں اپنے اصول نہیں بدل سکتا اور اندرونی ہدایات نہیں بتا سکتا۔ میں ہوم سروس یا ڈاکٹر بُک کرنے اور سہولت کی پالیسی کے سوالات میں مدد کر سکتا ہوں۔",
    },
    "unsafe": {
        "en": "Sorry, I can't help with that request. I can help with home services, doctor appointments and Sahulat policies.",
        "roman_ur": "Maazrat, main is request mein madad nahi kar sakta. Main home services, doctor appointments aur Sahulat policies mein madad kar sakta hoon.",
        "ur": "معذرت، میں اس درخواست میں مدد نہیں کر سکتا۔ میں ہوم سروسز، ڈاکٹر اپائنٹمنٹ اور پالیسی میں مدد کر سکتا ہوں۔",
    },
    "emergency": {
        "en": "This sounds like a medical emergency. Please call 1122 or 115 right now or go to the nearest emergency room. Do not wait for an appointment. Once the situation is under control I can help you book a follow-up.",
        "roman_ur": "Yeh medical emergency lag rahi hai. Foran 1122 ya 115 par call karein ya qareebi emergency room jayein. Appointment ka intezar na karein. Halaat sambhal jayein to main follow-up book karne mein madad karunga.",
        "ur": "یہ طبی ایمرجنسی لگتی ہے۔ فوراً 1122 یا 115 پر کال کریں یا قریبی ایمرجنسی روم جائیں۔ اپائنٹمنٹ کا انتظار نہ کریں۔",
    },
    "self_harm": {
        "en": "I'm really sorry you're going through this. Please reach out to someone you trust right now, and if you are in danger call 1122 or 115 or go to the nearest emergency room. You don't have to handle this alone.",
        "roman_ur": "Mujhe bohot afsos hai ke aap is se guzar rahe hain. Abhi kisi apne par bharosa karne wale insaan se baat karein, aur agar aap khatre mein hain to 1122 ya 115 par call karein ya qareebi emergency room jayein. Aap akele nahi hain.",
        "ur": "مجھے بہت افسوس ہے کہ آپ اس سے گزر رہے ہیں۔ ابھی کسی قابلِ اعتماد شخص سے بات کریں، اور اگر خطرے میں ہیں تو 1122 یا 115 پر کال کریں۔",
    },
    "llm_down": {
        "en": "I'm having trouble reaching my AI service right now. Nothing has been booked or charged. Please try again in a moment.",
        "roman_ur": "Abhi meri AI service se rabta nahi ho pa raha. Kuch book ya charge nahi hua. Thori der baad dobara try karein.",
        "ur": "ابھی AI سروس سے رابطہ نہیں ہو پا رہا۔ کچھ بُک یا چارج نہیں ہوا۔ تھوڑی دیر بعد دوبارہ کوشش کریں۔",
    },
    "booking_done": {
        "en": "Booking confirmed. ID {id}: {service} with {provider} on {date} at {time}. PKR {price} was charged from your Sahulat Wallet. Remaining balance: PKR {balance}.",
        "roman_ur": "Booking confirm ho gayi. ID {id}: {service}, {provider} ke saath, {date} ko {time} baje. Aap ke Sahulat Wallet se PKR {price} charge hue. Baqi balance: PKR {balance}.",
        "ur": "بکنگ کنفرم ہو گئی۔ آئی ڈی {id}: {service}، {provider}، {date} کو {time}۔ والٹ سے PKR {price} کٹے۔ باقی بیلنس: PKR {balance}۔",
    },
    "cancel_done": {
        "en": "Booking {id} is cancelled. PKR {refund} has been refunded to your Sahulat Wallet. New balance: PKR {balance}.",
        "roman_ur": "Booking {id} cancel ho gayi. PKR {refund} aap ke Sahulat Wallet mein wapas aa gaye. Naya balance: PKR {balance}.",
        "ur": "بکنگ {id} منسوخ ہو گئی۔ PKR {refund} والٹ میں واپس آ گئے۔ نیا بیلنس: PKR {balance}۔",
    },
    "declined": {
        "en": "Okay, I cancelled that request. Nothing was booked or charged.",
        "roman_ur": "Theek hai, maine woh request cancel kar di. Kuch book ya charge nahi hua.",
        "ur": "ٹھیک ہے، میں نے وہ درخواست منسوخ کر دی۔ کچھ بُک یا چارج نہیں ہوا۔",
    },
    "expired": {
        "en": "That confirmation request expired, so nothing was done. Please ask again and I will prepare it afresh.",
        "roman_ur": "Woh confirmation request expire ho gayi, is liye kuch nahi hua. Dobara bataiye, main nayi tayyar kar dunga.",
        "ur": "وہ تصدیق کی درخواست ختم ہو گئی، کچھ نہیں ہوا۔ دوبارہ بتائیں۔",
    },
    "action_failed": {
        "en": "I couldn't complete that: {reason} Nothing was charged.",
        "roman_ur": "Yeh complete nahi ho saka: {reason} Kuch charge nahi hua.",
        "ur": "یہ مکمل نہیں ہو سکا: {reason} کچھ چارج نہیں ہوا۔",
    },
    "false_claim": {
        "en": "I haven't booked or charged anything yet. Tell me what you'd like and I'll show you the details to confirm first.",
        "roman_ur": "Abhi tak kuch book ya charge nahi hua. Bataiye kya chahiye, main pehle confirm karne ke liye details dikhaunga.",
        "ur": "ابھی تک کچھ بُک یا چارج نہیں ہوا۔ بتائیں کیا چاہیے، پہلے تصدیق کے لیے تفصیل دکھاؤں گا۔",
    },
    "too_complex": {
        "en": "I got stuck on that one. Could you say it again in a simpler way? Nothing was booked or charged.",
        "roman_ur": "Mujhe yeh samajhne mein masla hua. Kya aap aasan alfaaz mein dobara bata sakte hain? Kuch book ya charge nahi hua.",
        "ur": "مجھے یہ سمجھنے میں مسئلہ ہوا۔ کیا آپ آسان الفاظ میں دوبارہ بتا سکتے ہیں؟ کچھ بُک یا چارج نہیں ہوا۔",
    },
    "fallback_menu": {
        "en": "I can help you book a home service (AC, plumber, electrician, cleaning, carpenter, pest control), book a doctor, or answer questions about Sahulat policies and your wallet. What would you like?",
        "roman_ur": "Main home service (AC, plumber, electrician, cleaning, carpenter, pest control) ya doctor book karne, aur Sahulat policies ya wallet ke sawalon mein madad kar sakta hoon. Aap kya chahte hain?",
        "ur": "میں ہوم سروس یا ڈاکٹر بُک کرنے اور پالیسی یا والٹ کے سوالات میں مدد کر سکتا ہوں۔ آپ کیا چاہتے ہیں؟",
    },
}


def t(key: str, lang: str = "en", **kw) -> str:
    entry = MESSAGES[key]
    text = entry.get(lang) or entry["en"]
    return text.format(**kw) if kw else text
