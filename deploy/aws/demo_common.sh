# demo_up.sh / demo_down.sh 공통 함수 (source 해서 사용)
set_schedule_state() {  # set_schedule_state <이름> <ENABLED|DISABLED>
  aws scheduler get-schedule --name "$1" --output json > /tmp/golf-sch.json 2>/dev/null || { echo "   일정 $1 없음 (건너뜀)"; return; }
  jq --arg s "$2" '{Name, GroupName, ScheduleExpression, ScheduleExpressionTimezone, FlexibleTimeWindow, Target, Description, StartDate, EndDate, KmsKeyArn, ActionAfterCompletion}
      | with_entries(select(.value != null)) | .State = $s' /tmp/golf-sch.json > /tmp/golf-sch-upd.json
  aws scheduler update-schedule --cli-input-json file:///tmp/golf-sch-upd.json >/dev/null
  echo "   일정 $1 → $2"
}
eb_status() {  # 종료되지 않은 환경의 상태 (없으면 None)
  aws elasticbeanstalk describe-environments --application-name "$EB_APP" --environment-names "$EB_ENV" \
    --query "Environments[?Status!='Terminated'] | [0].Status" --output text
}
eb_asg() {  # Beanstalk가 만든 Auto Scaling 그룹 이름
  aws elasticbeanstalk describe-environment-resources --environment-name "$EB_ENV" \
    --query 'EnvironmentResources.AutoScalingGroups[0].Name' --output text
}
