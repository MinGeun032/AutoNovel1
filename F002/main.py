import os
import json
import time
import re
from google import genai
from google.oauth2.service_account import Credentials
from googleapiclient.discovery import build
from dotenv import load_dotenv

load_dotenv()

# ==========================================
# ⚙️ 1. 설정 및 초기화
# ==========================================
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
DOCUMENT_ID = os.getenv("DOCS_ID")
GOOGLE_CRED_FILE = "credentials.json"

SHORT_TXT_DIR = "short_txt"
LONG_TXT_DIR = "long_txt"
STYLE_DNA_FILE = f"{SHORT_TXT_DIR}/style_dna.txt"
STORY_HISTORY_FILE = f"{LONG_TXT_DIR}/history.txt"
LAST_DRAFT_FILE = f"{SHORT_TXT_DIR}/last_draft.txt"

os.makedirs(SHORT_TXT_DIR, exist_ok=True)
os.makedirs(LONG_TXT_DIR, exist_ok=True)

client = genai.Client(api_key=GEMINI_API_KEY)
MODEL_NAME = "gemini-3-flash-preview"

# ==========================================
# 📂 2. 유틸리티 및 구글 문서 포맷팅 엔진
# ==========================================
def save_text(filepath, text):
    with open(filepath, "w", encoding="utf-8") as f:
        f.write(text)

def get_docs_service():
    scopes = ['https://www.googleapis.com/auth/documents']
    creds = Credentials.from_service_account_file(GOOGLE_CRED_FILE, scopes=scopes)
    return build('docs', 'v1', credentials=creds)

def get_doc_content(service, doc_id):
    return service.documents().get(documentId=doc_id).execute()

def extract_full_text(doc_obj):
    text = ""
    for element in doc_obj.get('body').get('content'):
        if 'paragraph' in element:
            for p_part in element['paragraph']['elements']:
                if 'textRun' in p_part:
                    text += p_part['textRun']['content']
    return text

def format_and_append_with_toc(service, doc_id, raw_text, topic_title):
    # 마크다운 출력 없애기.
    clean_text = raw_text.replace("**", "").replace("##", "").replace("#", "").replace("__", "").replace("*", "")
    section_header = f"SECTION. {topic_title}"
    
    # 1. 문서 상태 확인 및 목차 기준점 생성하기.
    doc = get_doc_content(service, doc_id)
    full_text = extract_full_text(doc)
    
    TOC_ANCHOR = "=== 목차 ==="
    BODY_ANCHOR = "=== 본문 ==="
    
    if TOC_ANCHOR not in full_text:
        setup_reqs = [{'insertText': {'location': {'index': 1}, 'text': f"{TOC_ANCHOR}\n\n{BODY_ANCHOR}\n\n"}}]
        service.documents().batchUpdate(documentId=doc_id, body={'requests': setup_reqs}).execute()
        doc = get_doc_content(service, doc_id)
        full_text = extract_full_text(doc)

    # 2. 문서 맨 끝에 추가
    end_idx = doc.get('body').get('content')[-1].get('endIndex') - 1
    body_insertion = f"\n\n{section_header}\n\n{clean_text}\n"
    
    req1 = [{'insertText': {'location': {'index': end_idx}, 'text': body_insertion}}]
    service.documents().batchUpdate(documentId=doc_id, body={'requests': req1}).execute()
    
    # 3. 본문 포맷팅 및 Heading 적용
    doc = get_doc_content(service, doc_id)
    format_reqs = []
    
    NAVY_BLUE = {'color': {'rgbColor': {'red': 0.0, 'green': 0.2, 'blue': 0.4}}}
    PURE_BLACK = {'color': {'rgbColor': {'red': 0.0, 'green': 0.0, 'blue': 0.0}}}

    for element in doc.get('body').get('content'):
        if 'paragraph' in element:
            start = element.get('startIndex')
            end = element.get('endIndex')
            para_text = "".join([p.get('textRun', {}).get('content', '') for p in element['paragraph']['elements']])
            
            # 새로 추가된 영역만 서식 적용
            if section_header in para_text and start >= end_idx:
                format_reqs.append({
                    'updateParagraphStyle': {
                        'range': {'startIndex': start, 'endIndex': end},
                        'paragraphStyle': {'namedStyleType': 'HEADING_2'},
                        'fields': 'namedStyleType'
                    }
                })
                format_reqs.append({
                    'updateTextStyle': {
                        'range': {'startIndex': start, 'endIndex': end},
                        'textStyle': {'weightedFontFamily': {'fontFamily': 'Nanum Gothic'}, 'foregroundColor': NAVY_BLUE, 'bold': True, 'fontSize': {'magnitude': 16, 'unit': 'PT'}},
                        'fields': 'weightedFontFamily,foregroundColor,bold,fontSize'
                    }
                })
            elif any(label in para_text for label in ["[서론", "[심층 분석", "[전략적 시사점", "[핵심 명제"]) and start >= end_idx:
                format_reqs.append({
                    'updateTextStyle': {
                        'range': {'startIndex': start, 'endIndex': end},
                        'textStyle': {'weightedFontFamily': {'fontFamily': 'Nanum Gothic'}, 'foregroundColor': PURE_BLACK, 'bold': True, 'fontSize': {'magnitude': 11, 'unit': 'PT'}},
                        'fields': 'weightedFontFamily,foregroundColor,bold,fontSize'
                    }
                })
            elif start >= end_idx:
                format_reqs.append({
                    'updateTextStyle': {
                        'range': {'startIndex': start, 'endIndex': end},
                        'textStyle': {'weightedFontFamily': {'fontFamily': 'Nanum Myeongjo'}, 'fontSize': {'magnitude': 11, 'unit': 'PT'}},
                        'fields': 'weightedFontFamily,fontSize'
                    }
                })

    service.documents().batchUpdate(documentId=doc_id, body={'requests': format_reqs}).execute()
    
    # 4. Heading ID 추출
    doc = get_doc_content(service, doc_id)
    heading_id = None
    
    for element in doc.get('body').get('content'):
        if 'paragraph' in element:
            para_text = "".join([p.get('textRun', {}).get('content', '') for p in element['paragraph']['elements']])
            if section_header in para_text:
                style = element.get('paragraph', {}).get('paragraphStyle', {})
                if 'headingId' in style:
                    heading_id = style['headingId']

    # 5. 상단 목차 구역에 하이퍼링크 연결
    if heading_id:
        doc = get_doc_content(service, doc_id)
        toc_insert_idx = extract_full_text(doc).find(BODY_ANCHOR)
        toc_entry_text = f"▶ {section_header}\n"
        
        toc_reqs = [
            {'insertText': {'location': {'index': toc_insert_idx}, 'text': toc_entry_text}},
            {'updateTextStyle': {
                'range': {'startIndex': toc_insert_idx, 'endIndex': toc_insert_idx + len(toc_entry_text) - 1},
                'textStyle': {
                    'link': {'headingId': heading_id},
                    'weightedFontFamily': {'fontFamily': 'Nanum Gothic'},
                    'fontSize': {'magnitude': 11, 'unit': 'PT'},
                    'foregroundColor': {'color': {'rgbColor': {'red': 0.1, 'green': 0.3, 'blue': 0.8}}}
                },
                'fields': 'link,weightedFontFamily,fontSize,foregroundColor'
            }}
        ]
        service.documents().batchUpdate(documentId=doc_id, body={'requests': toc_reqs}).execute()

# ==========================================
# 🚀 3. 심층 집필 이중 루프 코어 (분량 폭발)
# ==========================================
def write_next_section(service, book_struct, style_dna):
    history_file = STORY_HISTORY_FILE
    history = ""
    if os.path.exists(history_file):
        with open(history_file, "r", encoding="utf-8") as f:
            history = f.read().strip()
    
    # [기획]
    plan_prompt = f"전문 서적 기획자로서 지금까지 쓰여진 전체 요약({history})을 모두 읽고, 이 책의 대장정을 묵직하게 마무리하는 '에필로그(결론)'의 주제를 한 줄로 기획하라. 새로운 개념을 던지지 말고, 지금까지의 철학을 하나로 수렴시켜라."
    plan_res = client.models.generate_content(model=MODEL_NAME, contents=plan_prompt)
    next_topic = plan_res.text.strip()
    print(f"\n🎯 [주제 기획 완료] : {next_topic}")

    # [설계] - 여기서 4파트로 쪼갸가.
    dir_prompt = f"""주제 '{next_topic}'에 대해 책을 완결 짓는 웅장한 에필로그를 쓰려고 한다. 
    이 섹션을 다음 3개의 세부 파트로 나누어 JSON으로 설계하라.
    1. [시대적 회고] : 이 책이 관통해 온 거대한 변화의 흐름 총정리
    2. [행동 촉구] : 지식을 얻은 독자가 내일부터 당장 해야 할 구체적 제언
    3. [마지막 문장] : 독자의 가슴을 치는 강렬하고 철학적인 여운
    출력 형식: {{"sub_parts": [{{"title": "[소제목]", "focus": "구체적인 집필 지시"}}, ...]}}"""
    
    dir_res = client.models.generate_content(model=MODEL_NAME, config={'response_mime_type': 'application/json'}, contents=dir_prompt)
    outline = json.loads(dir_res.text)
    sub_parts = outline.get('sub_parts', [])

    print(f"🧩 '{next_topic}'을(를) {len(sub_parts)}개의 세부 파트로 쪼개어 심층 집필을 시작합니다.")

    # [내부 루프 집필] - 분량 늘리기.
    full_section_text = ""
    writer_config = {'system_instruction': f"당신은 최고 권위의 경제경영서 작가입니다. 마크다운 기호(**, ##, *)를 절대 쓰지 마세요.\n{style_dna}"}
    
    for idx, part in enumerate(sub_parts):
        print(f"   ✍️ 파트 [{idx+1}/{len(sub_parts)}] 쓰는 중: {part['title']} ...")
        inner_prompt = f"""
        현재 섹션 전체 주제: {next_topic}
        이전 파트까지 쓰여진 내용: {full_section_text[-1000:] if full_section_text else "이제 막 시작함"}
        
        지금 당장 깊게 파고들어 작성할 파트는 다음과 같다:
        소제목: {part['title']}
        집필 초점: {part['focus']}
        
        지시사항:
        1. 첫 줄에 소제목(예: {part['title']})을 괄호와 함께 적어라.
        2. 이 파트에 대해서만 최소 1,000자 이상의 고밀도 분석을 수행하라. 아직 전체 섹션의 결론을 맺지 마라.
        """
        part_res = client.models.generate_content(model=MODEL_NAME, config=writer_config, contents=inner_prompt)
        full_section_text += part_res.text.strip() + "\n\n"
        time.sleep(2) # API 제한 방지

    print(f"📚 섹션 집필 완료! (총 {len(full_section_text)}자 생성됨)")

    # [로컬 저장] - short_txt 폴더에 백업 해놓기.
    save_text(LAST_DRAFT_FILE, full_section_text)
    safe_title = re.sub(r'[\\/*?:"<>|]', "", next_topic) # 윈도우 파일명 오류 방지
    save_text(os.path.join(SHORT_TXT_DIR, f"{safe_title}_백업.txt"), full_section_text)
    print("💾 로컬 폴더(short_txt)에 원고 백업이 완료되었습니다.")

    # [요약 및 문서 업로드]
    arch_res = client.models.generate_content(model=MODEL_NAME, contents=f"다음 텍스트를 1줄로 요약하라: {full_section_text[:3000]}")
    with open(history_file, "a", encoding="utf-8") as f:
        f.write(f"\n▶ {next_topic}: {arch_res.text.strip()}")
        
    print("🔗 구글 문서에 하이퍼링크 목차와 본문을 삽입합니다...")
    format_and_append_with_toc(service, DOCUMENT_ID, full_section_text, next_topic)
    return next_topic

# ==========================================
# 🏁 4. 메인 루프 (외부 루프)
# ==========================================
def main():
    print("🖋️ AI 다중 도서 심층 자동화 엔진 가동 (Deep-Dive & Auto-ToC 지원)")
    service = get_docs_service()
    
    with open("book_structure.json", "r", encoding="utf-8") as f:
        book_struct = json.load(f)
    with open(STYLE_DNA_FILE, "r", encoding="utf-8") as f:
        style_dna = f.read().strip()

    # 몇 개의 챕터/섹션을 연속으로 돌릴지 설정하기. 대략 1~2개 정도 돌리면 적당할 듯. 너무 많이 돌리면 API 제한에 걸릴 수 있음.
    max_sections = 1 
    
    for i in range(max_sections):
        print(f"\n==================================================")
        print(f"🚀 [메인 루프 {i+1}/{max_sections}] 다음 챕터/섹션 생성 시작")
        print(f"==================================================")
        try:
            completed_topic = write_next_section(service, book_struct, style_dna)
            print(f"✅ '{completed_topic}' 완료 및 목차 연결 성공.")
            time.sleep(4) 
        except Exception as e:
            print(f"❌ 오류 발생: {e}")
            break

    print("\n🏁 모든 집필 및 백업 작업이 완벽하게 완료되었습니다!")

if __name__ == "__main__":
    main()