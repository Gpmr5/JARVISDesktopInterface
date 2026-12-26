# JARVIS Project 12 · Desktop Interface

## Milestone 1 · Desktop чат ба түүх

Tkinter дээр ажиллах локал desktop апп. [AIChatAssistant](../AIChatAssistant/README.md)-ийн API-аас чатны түүхийг уншиж, шинэ мессеж илгээнэ. Хариулт орж ирэх үеэрээ дэлгэцэд харагдана. Дээд хэсэгт backend болон Ollama загварын төлөв гарна.

### Ажиллуулах

Python 3.11+ болон Tkinter хэрэгтэй. Tkinter байхгүй Debian/Ubuntu орчинд `python3-tk` багц суулгана.

1. AIChatAssistant-ийг `8000` порт дээр асаана.
2. Энэ төслийн хавтсаас дараах командыг ажиллуулна.

```bash
python3 -m app.main
```

Өөр порт хэрэглэвэл `python3 -m app.main --backend http://127.0.0.1:8080` гэх мэтээр өгнө.

Зүүн талд өмнөх чатууд гарна. **Шинэ чат** дарж мессеж бичээд **Илгээх** эсвэл `Ctrl+Enter` дарна. Мессежийн хариу тасарвал **Дахин оролдох** товч өмнөх мессежийн ID-г ашиглана. **Сэргээх** товч түүх болон холболтын төлөвийг дахин шалгана.

Чатын түүх AIChatAssistant-ийн санд хадгалагддаг тул веб эсвэл desktop цонхны аль алинаас нээж болно.

```bash
python3 -m unittest discover -s tests
```

[Дараагийн milestone-ууд](MILESTONES.md)
