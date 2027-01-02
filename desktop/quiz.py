"""An optional local matching game. It never changes evidence, rankings or reading marks."""

import json
import random
from datetime import date

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QHBoxLayout, QTextBrowser

from .reading import preference, remember
from .study import Desk, Study
from .widgets import label

LETTERS = "甲乙丙"


class Round:
    """Freeze the three prompts and first answers for the current local date."""

    def __init__(self, home, papers, today=None):
        self.home = home
        self.day = (today or date.today()).isoformat()
        self.by_id = {}
        seen_titles = set()
        excerpts = set()
        for row in papers:
            title = " ".join(row["title"].casefold().split())
            excerpt = " ".join((row["abstract"] or "").split())[:360]
            if (
                len(excerpt) < 90
                or title in seen_titles
                or excerpt in excerpts
                or len(row["title"]) > 210
            ):
                continue
            seen_titles.add(title)
            excerpts.add(excerpt)
            self.by_id[row["reading_id"]] = row
        if len(self.by_id) < 3:
            raise ValueError(
                "需要至少三篇题名不同且带摘要的论文才能辨文。请先到藏书阁看看。"
            )
        old = json.loads(preference(home, "quiz", "{}"))
        if old.get("day") == self.day and all(
            k in self.by_id for q in old["questions"] for k in q
        ):
            self.questions = old["questions"]
            self.answers = old["answers"]
        else:
            rng = random.Random(self.day)
            keys = sorted(self.by_id)
            self.questions = []
            for correct in rng.sample(keys, 3):
                self.questions.append(
                    [correct, *rng.sample([k for k in keys if k != correct], 2)]
                )
            self.answers = []
            self.save()

    def save(self):
        remember(
            self.home,
            "quiz",
            json.dumps(
                {"day": self.day, "questions": self.questions, "answers": self.answers}
            ),
        )

    def choices(self, index):
        options = self.questions[index].copy()
        random.Random(self.day + str(index)).shuffle(options)
        return options

    def answer(self, index, key):
        if index != len(self.answers) or key not in self.questions[index]:
            raise ValueError("该题已经作答或选项已变化。")
        self.answers.append(key)
        try:
            self.save()
        except Exception:
            self.answers.pop()
            raise

    @property
    def score(self):
        return sum(k == self.questions[i][0] for i, k in enumerate(self.answers))


class Challenge(Study):
    def __init__(self, w, rows):
        super().__init__(w, "每日辨文", (1000, 725))
        self.game = Round(w.cabinet.home, rows)
        self.index = len(self.game.answers) if len(self.game.answers) < 3 else 0
        top = QHBoxLayout()
        self.heading("library")
        top.addWidget(label("辨摘录，选题名", "caption"))
        top.addStretch()
        self.score = label("", "accent", wrap=False)
        top.addWidget(self.score)
        self.body.addLayout(top)
        self.body.addWidget(
            label(
                "这段摘要出自哪篇论文？点击题名或按数字 1、2、3 作答，每题只记首次答案。",
                "sub",
            )
        )
        self.quote = QTextBrowser()
        self.quote.setStyleSheet(
            "QTextBrowser {font-size:12pt; color:#26372e; padding:15px 8px;}"
        )
        self.body.addWidget(self.quote, 1)
        self.options = []
        for index, letter in enumerate(LETTERS):
            option = self.action("", lambda i=index: self.choose(i))
            option.setObjectName("choice_" + letter)
            QShortcut(QKeySequence(str(index + 1)), self, activated=option.click)
            option.setStyleSheet("text-align:left")
            self.options.append(option)
            self.body.addWidget(option)
        self.note = label("", "accent")
        self.body.addWidget(self.note)
        line = QHBoxLayout()
        self.open = self.action("查阅原卷", self.inspect)
        line.addWidget(self.open)
        line.addStretch()
        line.addWidget(self.action("返回庭院", self.reject))
        self.next = self.action("下一题", self.advance, True)
        line.addWidget(self.next)
        self.body.addLayout(line)
        self.display()

    def display(self):
        q = self.game.questions[self.index]
        answered = self.index < len(self.game.answers)
        self.keys = self.game.choices(self.index)
        self.score.setText(f"第 {self.index + 1} / 3 题　·　答对 {self.game.score} 题")
        excerpt = " ".join(self.game.by_id[q[0]]["abstract"].split())
        self.quote.setPlainText(
            excerpt[:580].rsplit(" ", 1)[0] + "…" if len(excerpt) > 580 else excerpt
        )
        for i, key in enumerate(self.keys):
            title = self.game.by_id[key]["title"]
            b = self.options[i]
            width = max(400, self.width() - max(48, self.width() - 800) - 112)
            text = b.fontMetrics().elidedText(title, Qt.ElideRight, width)
            b.setText(str(i + 1) + " · " + LETTERS[i] + "　" + text.replace("&", "&&"))
            b.setToolTip(title)
            b.setAccessibleName(LETTERS[i] + " " + title)
            b.setEnabled(not answered)
            if answered and key == q[0]:
                b.setStyleSheet(
                    "text-align:left;color:#12493c;background:#dcebd9;border-color:#56816c;"
                )
            elif answered and key == self.game.answers[self.index]:
                b.setStyleSheet(
                    "text-align:left;color:#912f1a;background:#f6e2d0;border-color:#af5c40;"
                )
            else:
                b.setStyleSheet("text-align:left;")
        if answered:
            choice = self.game.answers[self.index]
            result = (
                "答对了！"
                if choice == q[0]
                else f"你选了{LETTERS[self.keys.index(choice)]}，答案是{LETTERS[self.keys.index(q[0])]}。"
            )
            if len(self.game.answers) == 3:
                result += f"　今日三题已完成，答对 {self.game.score} 题。"
            self.note.setText(result)
        else:
            self.note.setText("题目取自本机馆藏，答题不会更改论文评级。")
        self.open.setEnabled(answered)
        self.next.setEnabled(answered)
        self.next.setText("回顾第一题" if self.index == 2 else "下一题")

    def choose(self, i):
        self.game.answer(self.index, self.keys[i])
        self.display()

    def advance(self):
        self.index = (self.index + 1) % 3
        self.display()

    def inspect(self):
        key = self.game.questions[self.index][0]
        Desk(self.w, [self.game.by_id[key]]).exec()
