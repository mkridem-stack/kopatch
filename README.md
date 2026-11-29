# KoPatch — 스팀 게임 한글패치 도우미

한국어를 지원하지 않는 스팀 게임에 **자연스러운 한글패치**를 무료로 만들어 주는 프로그램입니다.

- **무료**: 프로그램도 무료이고, 번역 엔진도 무료로 쓸 수 있는 것만 지원합니다.
- **화면 보존**: 화면 위에 글자를 덮는 오버레이가 아니라, 게임 속 텍스트 자체를 바꿉니다.
  원래 폰트는 그대로 두고 **한글 글자에만** 한글 폰트를 쓰며, 대화창 폭에 맞춰 어절 단위로 줄을 바꿉니다.
- **번역 품질**: 용어집, 캐릭터별 말투, 앞 대사 문맥, 조사(은/는, 이/가) 자동 교정, 엑셀 검수를 지원합니다.
- **안전**: 바꾸는 파일은 모두 자동으로 백업되고, 버튼 하나로 원상 복구됩니다.

## 지원 게임

| 엔진 | 방식 | 상태 |
|---|---|---|
| **RPG Maker MV / MZ** | 데이터 파일을 직접 번역 (오프라인) | ✅ |
| **Ren'Py** (비주얼 노벨) | 게임을 1회 실행해 대사 추출 → 번역 → 실행 중 교체 | ✅ (실제 게임 테스트 필요) |
| **Unity** (Mono / IL2CPP) | BepInEx + XUnity.AutoTranslator 자동 설치, KoPatch 번역 서버 연동 | ✅ |
| **HTML5 / Electron** (`resources/app.asar`) | 파일에서 문장 추출·사전 번역 + 실행 중 화면 텍스트/캔버스 교체, 실시간 번역 서버 | ✅ |
| Unreal, Godot, GameMaker, RPG Maker VX Ace, WOLF RPG, KiriKiri, NW.js(package.nw) | 감지만 함 | 예정 |

## 번역 엔진 (모두 무료로 사용 가능)

| 엔진 | 품질 | 준비물 |
|---|---|---|
| Google 번역 | 보통 | 없음 (바로 사용) |
| **Google Gemini** ⭐ 추천 | 좋음 | [AI Studio](https://aistudio.google.com/apikey)에서 무료 키 발급 |
| Ollama / LM Studio | 모델에 따라 다름 | 내 PC에 설치, 완전 오프라인 (그래픽카드 권장) |
| DeepL API Free | 좋음 | 무료 가입, 월 50만 자 |

AI 엔진(Gemini, Ollama)은 용어집, 말투, 문맥을 이해해서 번역하므로 가장 자연스럽습니다.

## 사용법

1. `KoPatch.exe`를 실행합니다. 스팀 게임은 자동으로 표시되고, 다른 곳에 있는 게임은
   **[게임 폴더 추가]**나 **[게임 모음 폴더 검색]**(예: `D:\Games`)으로 등록합니다.
   압축을 풀어 폴더가 한 단계 더 들어가 있어도 알아서 찾습니다.
2. 게임을 고르고 번역 엔진을 선택합니다.
3. 엔진에 따라 진행합니다.
   - **RPG Maker / Ren'Py**: **[한글패치 시작]**을 누르고 끝나면 게임을 실행합니다.
   - **HTML5 / Electron**: **[한글패치 시작]** 후 게임을 실행합니다. 영어로 남는 문장이 있으면
     **[실시간 번역 서버 시작]**을 켜고 플레이하면 그 자리에서 번역되고, 다음 [한글패치 시작] 때 사전에 저장됩니다.
   - **HTML5 / Electron (파일 보호됨)**: 게임이 파일 변조 검사를 하면 게임 파일을 건드리지 않고,
     **[① 번역 준비]** 후 **[② ▶ 한글로 게임 실행]**으로 KoPatch가 게임을 켜면서 번역을 넣습니다.
   - **Unity**: **[① 번역 모드 설치]**와 **[② 번역 서버 시작]**을 누른 뒤 스팀에서 게임을 실행합니다.
     게임 중에 나오는 문장이 실시간으로 번역되고 저장됩니다. 한 번 번역된 문장은 다음부터 즉시 표시됩니다.
4. 번역을 더 다듬고 싶으면 다음 기능을 씁니다.
   - **[용어집 편집]**: 고유명사 번역(`Ember Knight = 잿불 기사`)과 말투(`Aria = 반말, 활발한 소녀`)를 지정합니다.
   - **[번역 검수(CSV)]**: 엑셀에서 번역을 고친 뒤 다시 가져오면, 고친 번역은 자동 번역이 덮어쓰지 않습니다.
5. 패치를 지우려면 **[원상 복구]**를 누릅니다. 스팀의 "게임 파일 무결성 검사"로도 복구됩니다.

### 명령줄

```bash
python -m kopatch list
```

```bash
python -m kopatch --backend gemini --key <API키> patch "C:\...\steamapps\common\게임"
```

```bash
python -m kopatch unity "C:\...\steamapps\common\게임"
```

```bash
python -m kopatch restore "C:\...\steamapps\common\게임"
```

## 직접 빌드하기

외부 라이브러리 없이 파이썬 표준 라이브러리만 사용합니다.

- 실행: `python -m kopatch` (Python 3.10 이상)
- exe 만들기: 윈도우에서 `build_exe.bat`을 실행합니다. GitHub에서 Release를 만들면 Actions가 자동으로 빌드해 첨부합니다.
- 테스트:

```bash
python -m unittest discover -s tests
```

## 구조

```
kopatch/
├── textutil.py      제어코드 보호(⟦0⟧ 토큰), 조사 교정, 화면 폭 줄바꿈
├── translator.py    캐시 → 보호 → 번역 → 검증 → 실패 시 조각 번역 → 저장
├── backends/        google, deepl, llm(Gemini/Ollama/LM Studio)
├── engines/         rpgmaker, renpy(+훅 스크립트), unity, 미지원 엔진 감지
├── server.py        Unity(XUnity)용 로컬 번역 서버 (요청을 모아 일괄 번역)
├── cache.py         번역 메모리(SQLite) + CSV 검수
├── glossary.py      용어집/말투/게임정보
├── fonts.py         무료 한글 폰트(나눔, 프리텐다드, 갈무리) 자동 다운로드
├── steam.py         스팀 라이브러리 검색
└── gui.py           GUI (tkinter)
```

## 주의

- 작업 파일(번역 캐시, 용어집, 백업)은 게임 폴더의 `_kopatch/`에 저장됩니다.
- API 키는 `%USERPROFILE%\.kopatch\settings.json`에 평문으로 저장됩니다. 공용 PC에서는 주의하세요.
- 한글패치를 배포할 때는 **번역 텍스트만** 배포하고 게임 원본 파일은 배포하지 마세요.
  Unity는 [배포용 패치 만들기]로 번역 파일만 묶을 수 있습니다.
- 온라인 게임이나 안티치트가 있는 게임에는 모드 로더(BepInEx)를 쓰지 마세요. 계정이 정지될 수 있습니다.
- 게임마다 모딩 관련 약관이 다를 수 있습니다.

## 라이선스

MIT. 외부 구성요소인 BepInEx(LGPL), XUnity.AutoTranslator(MIT), 한글 폰트(OFL)는 각자의 라이선스를 따릅니다.
