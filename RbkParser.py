import requests as rq
from bs4 import BeautifulSoup as bs
from datetime import datetime, timedelta
from IPython import display
import json


class rbc_parser:
    def __init__(self):
        pass

    def _get_url(self, param_dict: dict) -> str:
        """
        Возвращает URL для запроса json таблицы со статьями
        """
        url = 'https://www.rbc.ru/search/ajax/?' + \
              'project={0}&'.format(param_dict['project']) + \
              'category={0}&'.format(param_dict['category']) + \
              'dateFrom={0}&'.format(param_dict['dateFrom']) + \
              'dateTo={0}&'.format(param_dict['dateTo']) + \
              'page={0}&'.format(param_dict['page']) + \
              'query={0}&'.format(param_dict['query']) + \
              'material={0}'.format(param_dict['material'])

        return url

    def _get_search_list(self, param_dict: dict,
                         include_text: bool = True) -> list:
        """
        Возвращает list со списком статей (словарей)

        include_text: bool
        ### Если True, статьи возвращаются с текстами
        """
        url = self._get_url(param_dict)
        r = rq.get(url)
        items = r.json().get('items', [])

        if include_text and items:
            for item in items:
                overview, text = self._get_article_data(item['fronturl'])
                item['overview'] = overview
                item['text'] = text

        if items and 'publish_date_t' in items[0]:
            items.sort(key=lambda x: x.get('publish_date_t', 0))

        return items

    def _iterable_load_by_page(self, param_dict) -> list:
        param_copy = param_dict.copy()
        results = []

        result = self._get_search_list(param_copy)
        results.extend(result)

        while result:
            param_copy['page'] = str(int(param_copy['page']) + 1)
            result = self._get_search_list(param_copy)
            results.extend(result)

        return results

    def _get_article_data(self, url: str):
        """
        Возвращает описание и текст статьи по ссылке
        """
        r = rq.get(url)
        soup = bs(r.text, features="lxml")
        div_overview = soup.find('div', {'class': 'article__text__overview'})
        if div_overview:
            overview = div_overview.text.replace('<br />', '\n').strip()
        else:
            overview = None
        p_text = soup.find_all('p')
        if p_text:
            text = ' '.join(map(lambda x:
                                x.text.replace('<br />', '\n').strip(),
                                p_text))
        else:
            text = None

        return overview, text

    def get_articles(self,
                     param_dict,
                     time_step=1,
                     save_every=5,
                     save_json=True) -> list:
        """
        Функция для скачивания статей интервалами через каждые time_step дней.
        Возвращает единый список словарей.
        """
        param_copy = param_dict.copy()
        time_step = timedelta(days=time_step)
        dateFrom = datetime.strptime(param_copy['dateFrom'], '%d.%m.%Y')
        dateTo = datetime.strptime(param_copy['dateTo'], '%d.%m.%Y')
        if dateFrom > dateTo:
            raise ValueError('dateFrom should be less than dateTo')

        out = []
        save_counter = 0

        while dateFrom <= dateTo:
            param_copy['dateTo'] = (dateFrom + time_step).strftime("%d.%m.%Y")
            if dateFrom + time_step > dateTo:
                param_copy['dateTo'] = dateTo.strftime("%d.%m.%Y")
            print('Parsing articles from ' + param_copy['dateFrom'] + ' to ' + param_copy['dateTo'])
            out.extend(self._iterable_load_by_page(param_copy))
            dateFrom += time_step + timedelta(days=1)
            param_copy['dateFrom'] = dateFrom.strftime("%d.%m.%Y")
            save_counter += 1
            if save_counter == save_every:
                display.clear_output(wait=True)
                with open("/tmp/checkpoint_list.json", "w", encoding="utf-8") as f:
                    json.dump(out, f, ensure_ascii=False, indent=4)
                print('Checkpoint saved!')
                save_counter = 0

        if save_json:
            filename = "rbc_{}_{}.json".format(param_dict['dateFrom'], param_dict['dateTo'])
            with open(filename, "w", encoding="utf-8") as f:
                json.dump(out, f, ensure_ascii=False, indent=4)
        print('Finish')

        return out


use_parser = "РБК"

query = 'РБК'
project = "rbcnews"
category = "TopRbcRu_economics"
material = ""
dateFrom = '2024-04-22'
dateTo = "2024-04-23"
page = 0

if use_parser == "РБК":
    param_dict = {'query': query,
                  'project': project,
                  'category': category,
                  'dateFrom': datetime.strptime(dateFrom, '%Y-%m-%d').strftime('%d.%m.%Y'),
                  'dateTo': datetime.strptime(dateTo, '%Y-%m-%d').strftime('%d.%m.%Y'),
                  'page': str(page),
                  'material': material}

print(use_parser, "- param_dict:", param_dict)

assert use_parser == "РБК"
parser = rbc_parser()
news_list = parser._get_search_list(param_dict, include_text=True)

print(f"Найдено новостей: {len(news_list)}\n")

# Построчный вывод новостей в консоль вместе с полным текстом
for i, news in enumerate(news_list, 1):
    print(f"{i}. {news.get('title')} ({news.get('publish_date')})")
    print(f"   Ссылка: {news.get('fronturl')}")
    if news.get('overview'):
        print(f"   Кратко: {news.get('overview')}")
    if news.get('text'):
        print(f"   Текст:\n{news.get('text')}")
    print("-" * 50)




#Инструкия

#project - проекты РБК. Возможные значения: ["rbcnews", "rbctv", "rbcstyle", "sport", "realty", "crypto", "autonews", "quote", "bc3", "trends"]
#category - рубрики: ["TopRbcRu_economics", "TopRbcRu_auto", "TopRbcRu_business", "TopRbcRu_money", "TopRbcRu_realty", "TopRbcRu_society", "TopRbcRu_politics", "TopRbcRu_own_business", "TopRbcRu_specials", "TopRbcRu_technology_and_media", "TopRbcRu_finances"]
#material - материалы: ["video", "quiz", "interview", "research", "card", "opinion", "multimedia", "short_news", "olympics_online", "online", "investigation", "rating", "article_specproject", "article", "story"]
#dateFrom - с даты
#dateTo - по дату
#page - смещение запроса (с шагом 20)

#Deprecated:
#offset - смещение поисковой выдачи
#limit - лимит запроса, максимум 20
