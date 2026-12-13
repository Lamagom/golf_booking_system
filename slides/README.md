# 연암 CC 골프장 운영시스템 · AWS 연계 발표 슬라이드

- 웹 슬라이드: `index.html` (GitHub Pages로 공개)
- 발표용: `slides.pptx` (PowerPoint, 발표자 노트에 대본, 실제 AWS 녹화 화면 · 백업 영상 포함)
- 코드 흐름형(작년 대표 발표 스타일): `slides_codeflow.pptx` 15장, 실제 코드 조각 + 화살표 + 실제 AWS 녹화 화면. 다시 만들기 `python tools/build_codeflow.py`, 콘솔 캡처는 `assets/aws/`(dynamodb-lock, sqs-dlq, sns-subscriptions, cloudwatch-alarm .png)에 넣으면 14번째 장 자리가 채워짐
- 발표 진행표: [`PRESENTER_GUIDE.md`](PRESENTER_GUIDE.md)

## 조작
| 키 | 동작 |
|---|---|
| → / Space / PageDown | 다음 (발표용 리모컨 가능) |
| ← / PageUp | 이전 |
| F | 전체 화면 |
| N | 발표자 메모 |
| O | 슬라이드 목록 |
| 1~9 | 해당 번호로 이동 |

## 이미지·영상 교체 (파일만 넣으면 자동 반영)
아래 이름으로 넣으면 점선 자리 표시가 실제 이미지로 바뀝니다.

| 파일 | 슬라이드 |
|---|---|
| `assets/video/demo.mp4` (+ 선택 `poster.png`) | 5 시연 영상 (약 1분) |
| `assets/aws/live-tail.png` | 6 CloudWatch Live Tail |
| `assets/aws/eb-health.png` | 6 Elastic Beanstalk 인스턴스 2대 |
| `assets/aws/s3-object.png` | 7 S3 scorecards/ 새 객체 |
| `assets/aws/asg-activity.png` | 7 Auto Scaling 활동 |
| `assets/aws/dynamodb-lock.png` | 부록 C |
| `assets/aws/sqs-dlq.png` | 부록 C |
| `assets/aws/cloudwatch-dashboard.png` | 부록 C |
| `assets/aws/cloudwatch-alarm.png` | 부록 C |

pptx의 실제 AWS 화면은 `assets/rec/`(시연 영상에서 뽑은 장면)를 씁니다. `assets/aws/`에 콘솔 캡처를 넣으면 pptx에 "부록 D"가 추가됩니다.

pptx 다시 만들기: `pip install python-pptx pillow` 후 `python tools/build_pptx.py`

캡처할 때 계정 ID, 액세스 키, 전화번호가 보이지 않게 가려 주세요. 영상은 100MB 이하(GitHub 제한)로.

이름·학번은 `index.html`의 `이름 · 학번`, `tools/build_pptx.py`의 같은 문구를 바꾸면 됩니다.

## 라이브 시연 모드
- 앱 서버에서 열면 라이브: `http://<EB 주소>/present/` (앱의 `frontend/present/`에 같은 슬라이드가 들어 있음)
  - 시연 계정으로 자동 로그인, 오른쪽에 실제 클라우드 흐름 창, LIVE ①~⑤ 버튼이 실제 API를 호출
  - LIVE 시작 장의 [흐름 기록 비우기]로 깨끗하게 시작
- GitHub Pages(https)에서는 http 앱을 불러올 수 없어서(브라우저 보안: 혼합 콘텐츠) 보기 모드: 캡처 + "라이브 발표 화면 열기" 버튼
- EB 주소가 바뀌면 `assets/live-config.js`의 `APP`만 고치기
- 버튼을 누른 뒤 화살표 키가 안 먹으면 슬라이드 빈 곳을 한 번 클릭
