"""Append the reviewed public-FAQ additions to an existing MORU database."""

import argparse
import csv
from contextlib import closing
from pathlib import Path

from mock_shop.app import BUNDLED_DATA, CATEGORIES, Shop, default_folder, utcnow


def import_public_data(shop):
    with (BUNDLED_DATA / 'knowledge.csv').open(encoding='utf-8-sig', newline='') as source:
        faqs = [row for row in csv.DictReader(source) if row['source_type'] == '공식 FAQ 참고·MORU 재작성']
    with (BUNDLED_DATA / 'demo_questions.csv').open(encoding='utf-8-sig', newline='') as source:
        inquiries = [row for row in csv.DictReader(source) if row['id'].startswith('P')]
    if any(row['category'] not in CATEGORIES or not row['question'].strip() for row in faqs + inquiries):
        raise ValueError('추가 데이터의 분류와 질문을 확인해 주세요.')
    if any(not row['answer'].strip() or not row['source_url'].startswith('https://') for row in faqs):
        raise ValueError('FAQ의 답변과 공개 출처를 확인해 주세요.')
    with shop.lock, closing(shop.connect()) as db, db:
        db.execute('BEGIN IMMEDIATE')
        before = db.total_changes
        for row in faqs:
            db.execute('INSERT OR IGNORE INTO faqs VALUES(?,?,?,?,?,?,?,?)',
                       tuple(row[key] for key in ('id', 'question', 'answer', 'category', 'conditions', 'auto_ok', 'source_url', 'note')))
        faq_count = db.total_changes - before
        before = db.total_changes
        stamp = utcnow()
        for index, row in enumerate(inquiries, 1):
            db.execute('INSERT OR IGNORE INTO questions(source_id,body,category,author,created_at,updated_at) VALUES(?,?,?,?,?,?)',
                       (row['id'], row['question'], row['category'], f'공개FAQ테스트{index:03d}', stamp, stamp))
        return {'faqs_added': faq_count, 'questions_added': db.total_changes - before}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='MORU에 공개 FAQ 기반 추가 자료를 적재합니다.')
    parser.add_argument('--data-dir', type=Path, default=default_folder())
    args = parser.parse_args()
    print(import_public_data(Shop(args.data_dir)))
