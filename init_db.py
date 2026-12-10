"""DB 초기화 스크립트.

사용법:
    python init_db.py           # 테이블 생성 + 비어 있으면 더미 데이터 생성
    python init_db.py --reset   # 모든 테이블 삭제 후 재생성 + 더미 데이터 생성 (오늘 기준 -7일 ~ +7일)
"""
import argparse

from app.seed import DEMO_PHONE, init_db

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="골프장 예약 DB 초기화")
    parser.add_argument("--reset", action="store_true", help="기존 데이터를 모두 지우고 다시 생성")
    args = parser.parse_args()
    result = init_db(reset=args.reset, seed_if_empty=True)
    if result["seeded"]:
        print(f"더미 데이터 생성 완료: 코스 {result['courses']}개, 티타임 {result['tee_times']}개, "
              f"예약 {result['reservations']}건 (시연용 고객 휴대폰: {DEMO_PHONE})")
    else:
        print("이미 데이터가 있어 건너뛰었습니다. 초기화하려면 --reset 옵션을 사용하세요.")
