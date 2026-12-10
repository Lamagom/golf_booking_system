# 연암 CC 골프장 운영시스템 · AWS 연계 발표 슬라이드

- 웹 슬라이드: `index.html` (GitHub Pages로 공개)
- 백업: `slides.pptx` (같은 내용, 발표자 메모 포함)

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

pptx 다시 만들기: `pip install python-pptx pillow` 후 `python tools/build_pptx.py`

캡처할 때 계정 ID, 액세스 키, 전화번호가 보이지 않게 가려 주세요. 영상은 100MB 이하(GitHub 제한)로.

이름·학번은 `index.html`의 `이름 · 학번`, `tools/build_pptx.py`의 같은 문구를 바꾸면 됩니다.
