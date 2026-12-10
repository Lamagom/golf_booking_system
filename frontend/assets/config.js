// API 서버 주소. 로컬에서는 빈 문자열(같은 서버)로 두면 됩니다.
// Phase 2: S3/CloudFront로 정적 파일을 분리하면 CloudFront의 /api/* 동작이 EC2(ALB)로 전달되므로 그대로 "" 사용.
//          CloudFront 없이 S3 웹사이트 주소로 직접 접속할 때만 "http://<EC2 또는 ALB 주소>" 로 바꿉니다.
window.API_BASE = "";
