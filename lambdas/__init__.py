"""AWS Lambda 워커. 배포 시 app/ 패키지와 함께 하나의 zip으로 묶어 3개 함수가 핸들러만 다르게 사용합니다.
  booking_worker   : lambdas.booking_worker.handler    (트리거: SQS golf-booking-queue)
  score_ocr_worker : lambdas.score_ocr_worker.handler  (트리거: S3 ObjectCreated, 접두사 scorecards/)
  batch_worker     : lambdas.batch_worker.handler      (트리거: EventBridge Scheduler / 규칙)
"""
