from google import genai
from google.genai import types
import httpx
import xmltodict
import json
import warnings
from rapidfuzz import process, fuzz  # New: Smart matching library

# Silence SDK warnings
warnings.filterwarnings("ignore", message=".*non-text parts.*")

TALLY_URL = "http://localhost:9000"
GEMINI_KEY = "AIzaSyBFk9aQX66NXWsZ800ElOmHWfVWUM8_w9k"
client = genai.Client(api_key=GEMINI_KEY)

# --- NEW: CACHE SYSTEM ---
ALL_LEDGERS = []

def sync_ledger_list():
    """Fetches every ledger name from Tally to build a local search index."""
    global ALL_LEDGERS
    xml_request = """
    <ENVELOPE>
        <HEADER>
            <VERSION>1</VERSION>
            <TALLYREQUEST>Export</TALLYREQUEST>
            <TYPE>Collection</TYPE>
            <ID>List of Ledgers</ID>
        </HEADER>
        <BODY>
            <DESC>
                <STATICVARIABLES><SVEXPORTFORMAT>$$SysName:XML</SVEXPORTFORMAT></STATICVARIABLES>
            </DESC>
        </BODY>
    </ENVELOPE>"""
    try:
        res = httpx.post(TALLY_URL, content=xml_request, timeout=10.0)
        data = xmltodict.parse(res.text)
        # Extract names into a simple list
        ledger_objs = data['ENVELOPE']['BODY']['DATA']['COLLECTION']['LEDGER']
        # Handle case where there might be only 1 ledger (xmltodict makes it a dict instead of list)
        if isinstance(ledger_objs, dict): ledger_objs = [ledger_objs]
        
        ALL_LEDGERS = [l['@NAME'] for l in ledger_objs]
        print(f"✅ Synced {len(ALL_LEDGERS)} ledgers from Tally.")
    except Exception as e:
        print(f"❌ Failed to sync: {e}")

def get_best_match(user_provided_name):
    """Finds the closest actual ledger name, even with typos."""
    # We find the best match from our synced list
    # result returns: (Matched Name, Score, Index)
    match = process.extractOne(user_provided_name, ALL_LEDGERS, scorer=fuzz.WRatio)
    if match and match[1] > 70: # 70% similarity threshold
        return match[0]
    return None

def ask_tally_robust(user_prompt):
    # Step 1: AI extracts the "intent" name
    response = client.models.generate_content(
        model="gemini-3-flash-preview", 
        contents=user_prompt,
        config=types.GenerateContentConfig(
            system_instruction="Extract the account name. Respond ONLY with raw JSON: {'name': 'NAME'}"
        )
    )
    extracted_name = json.loads(response.text.strip().replace('```json', '').replace('```', '')).get("name")

    # Step 2: FUZZY MATCHING (The Magic Step)
    correct_name = get_best_match(extracted_name)
    
    if not correct_name:
        return f"I couldn't find anything similar to '{extracted_name}' in your Tally ledgers."

    # Step 3: Fetch exact data using the CORRECT name
    xml_request = f"""
    <ENVELOPE>
        <HEADER>
            <VERSION>1</VERSION>
            <TALLYREQUEST>Export</TALLYREQUEST>
            <TYPE>Object</TYPE>
            <SUBTYPE>Ledger</SUBTYPE>
            <ID TYPE="Name">{correct_name}</ID>
        </HEADER>
        <BODY>
            <DESC>
                <STATICVARIABLES><SVEXPORTFORMAT>$$SysName:XML</SVEXPORTFORMAT></STATICVARIABLES>
                <FETCHLIST><FETCH>Name</FETCH><FETCH>ClosingBalance</FETCH></FETCHLIST>
            </DESC>
        </BODY>
    </ENVELOPE>"""
    
    tally_res = httpx.post(TALLY_URL, content=xml_request)
    data = xmltodict.parse(tally_res.text)
    balance = data['ENVELOPE']['BODY']['DATA']['TALLYMESSAGE']['LEDGER']['CLOSINGBALANCE']['#text']

    # Step 4: Final Summary
    summary = client.models.generate_content(
        model="gemini-3-flash-preview", 
        contents=f"User asked for {extracted_name}. We found {correct_name} with balance {balance}. Respond naturally."
    )
    return summary.text

# Initialize and Start Loop
sync_ledger_list() 
while True:
    query = input("\nAsk Tally: ")
    if query.lower() in ['exit', 'quit']: break
    print("🤖", ask_tally_robust(query))