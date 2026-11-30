"""Create ten rule-evaluation records from live retrieval and model answers."""
import argparse
import asyncio
import json
from pathlib import Path

from agents.langchain_client import chat_model
from schemas.models import SearchInput
from tools.regulatory_retriever import retrieve_regulation


# Expected answers are review targets, never sent to the answering model.
QUESTIONS = [
    ('q01', 'How soon must a bank investigate an electronic fund transfer error notice?',
     'Checking or savings account', '1005.11(c)',
     'Generally determine whether an error occurred within 10 business days of receiving notice.'),
    ('q02', 'After finishing an electronic fund transfer error investigation, when must the bank report its results?',
     'Checking or savings account', '1005.11(c)',
     'Report the results within three business days after completing the investigation.'),
    ('q03', 'After determining an electronic fund transfer error occurred, when must the bank correct it?',
     'Checking or savings account', '1005.11(c)',
     'Correct the error within one business day after determining it occurred.'),
    ('q04', 'When can an electronic fund transfer error investigation take up to 45 days?',
     'Checking or savings account', '1005.11(c)(2)',
     'When the institution cannot complete its investigation within 10 business days and meets the conditions in paragraph (c)(2).'),
    ('q05', 'What initial investigation period applies to an electronic transfer within 30 days of the first deposit to a new account?',
     'Checking or savings account', '1005.11(c)(3)(i)',
     '20 business days replace the ordinary 10 business days.'),
    ('q06', 'Can a credit card statement charge made by someone without authority be a billing error?',
     'Credit card', '1026.13(a)(1)',
     'Yes. A statement charge not made by the consumer or an authorized person is a billing error.'),
    ('q07', 'Can a failure to credit a payment properly be a credit card billing error?',
     'Credit card', '1026.13(a)(4)',
     'Yes. A creditor failing to credit a payment or other credit properly is a billing error.'),
    ('q08', 'How long does a consumer have to send a qualifying credit card billing error notice after the first statement showing it?',
     'Credit card', '1026.13(b)(1)',
     'The creditor must receive the notice at the disclosed address no later than 60 days after transmitting the first statement reflecting the error.'),
    ('q09', 'When must a creditor acknowledge a qualifying credit card billing error notice?',
     'Credit card', '1026.13(c)',
     'Within 30 days of receiving the notice, unless the creditor completed the applicable resolution procedures within that period.'),
    ('q10', 'What is the outer resolution period for a qualifying credit card billing error notice?',
     'Credit card', '1026.13(c)(2)',
     'Within two complete billing cycles, and in no event later than 90 days after receipt.'),
]


async def prepare(output: Path):
    records = []
    async with chat_model(agent_tools=False) as model:
        for question_id, query, product, expected_id, expected_answer in QUESTIONS:
            search = await retrieve_regulation(SearchInput(search_query=query, product=product))
            documents = search['documents']
            if not documents:
                raise RuntimeError(f'{question_id}: Azure AI Search returned no regulatory paragraphs')
            context = '\n\n'.join(
                f"Paragraph {doc['paragraph_id']}\n{doc['content']}\nSource: {doc['source_url']}"
                for doc in documents)
            answer = await model.ainvoke([
                ('system', 'Answer the regulatory question using only the retrieved context. '
                 'Be concise. Cite a paragraph ID and its source URL. If the context does not '
                 'support an answer, say so. Do not infer missing regulatory text.'),
                ('human', json.dumps({'question': query, 'retrieved_context': context})),
            ])
            if not isinstance(answer.content, str) or not answer.content.strip():
                raise RuntimeError(f'{question_id}: chat model returned no text answer')
            records.append({'id': question_id, 'query': query, 'product': product,
                            'expected_paragraph_id': expected_id,
                            'expected_answer': expected_answer,
                            'retrieved_paragraph_ids': [doc['paragraph_id'] for doc in documents],
                            'context': context, 'response': answer.content.strip()})
            print(f'{question_id}/10 retrieved={len(documents)} '
                  f'expected_hit={expected_id in records[-1]["retrieved_paragraph_ids"]}', flush=True)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(''.join(json.dumps(record, ensure_ascii=False) + '\n' for record in records),
                      encoding='utf-8')
    print(f'Prepared {len(records)} actual question/answer records in {output}', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=Path('evaluation/rule_questions.jsonl'))
    args = parser.parse_args()
    asyncio.run(prepare(args.output))


if __name__ == '__main__':
    main()

