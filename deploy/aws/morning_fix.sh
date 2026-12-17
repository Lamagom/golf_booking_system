#!/bin/bash
# Presentation-day one-shot recovery (run in CloudShell after Start Lab).
#   bash morning_fix.sh          -> fix + purge DLQ + preflight
#   bash morning_fix.sh --keep-dlq  -> same, but keep DLQ messages
URL=http://yeonam-golf-242269.us-east-1.elasticbeanstalk.com
ENV=golf-api-prod
DLQ=$(aws sqs get-queue-url --queue-name golf-booking-dlq --query QueueUrl --output text)
ASG=$(aws elasticbeanstalk describe-environment-resources --environment-name $ENV --query 'EnvironmentResources.AutoScalingGroups[0].Name' --output text)
ok() { [ "$(curl -s -m 5 -o /dev/null -w '%{http_code}' $URL/api/health)" = 200 ]; }

echo "[1/5] Keep the same EB server across Lab stop/start, and start stopped servers"
aws autoscaling suspend-processes --auto-scaling-group-name $ASG --scaling-processes HealthCheck ReplaceUnhealthy AZRebalance
STOPPED=$( (aws ec2 describe-instances --filters Name=tag:Name,Values=golf-ops Name=instance-state-name,Values=stopped --query 'Reservations[].Instances[].InstanceId' --output text; \
            aws ec2 describe-instances --filters Name=tag:elasticbeanstalk:environment-name,Values=$ENV Name=instance-state-name,Values=stopped --query 'Reservations[].Instances[].InstanceId' --output text) | xargs)
if [ -n "$STOPPED" ]; then
  echo "  starting $STOPPED"
  aws ec2 start-instances --instance-ids $STOPPED --query 'StartingInstances[].CurrentState.Name' --output text
  aws ec2 wait instance-running --instance-ids $STOPPED && echo "  running"
else echo "  all running"; fi

echo "[2/5] SQS -> booking_worker trigger"
for u in $(aws lambda list-event-source-mappings --function-name golf-booking-worker --query 'EventSourceMappings[].UUID' --output text); do
  st=$(aws lambda get-event-source-mapping --uuid $u --query State --output text)
  if [ "$st" = Enabled ]; then echo "  Enabled"; else
    aws lambda update-event-source-mapping --uuid $u --enabled --query State --output text
    for i in $(seq 12); do sleep 5; st=$(aws lambda get-event-source-mapping --uuid $u --query State --output text); [ "$st" = Enabled ] && break; done
    echo "  $st"
  fi
done

echo "[3/5] App health (waits up to 3 min for boot)"
for i in $(seq 12); do ok && break; sleep 15; done
if ok; then echo "  app OK"; else
  IID=$(aws autoscaling describe-auto-scaling-groups --auto-scaling-group-names $ASG --query 'AutoScalingGroups[0].Instances[0].InstanceId' --output text)
  echo "  app not answering -> replacing EB server $IID (5-8 min)"
  aws autoscaling terminate-instance-in-auto-scaling-group --instance-id $IID --no-should-decrement-desired-capacity --query Activity.StatusCode --output text
  for i in $(seq 48); do sleep 15; ok && break; echo "  $(date +%T) waiting..."; done
  ok && echo "  app OK" || echo "  STILL DOWN - tell Claude"
fi

echo "[4/5] DLQ"
if [ "$1" != "--keep-dlq" ]; then aws sqs purge-queue --queue-url $DLQ && echo "  purged (alarm returns to OK in ~2 min)"; else echo "  kept"; fi

echo "[5/5] preflight"
sleep 5
[ -f ~/preflight.py ] || curl -sL -o ~/preflight.py https://raw.githubusercontent.com/Lamagom/golf_booking_system/main/deploy/aws/preflight.py
python3 ~/preflight.py
