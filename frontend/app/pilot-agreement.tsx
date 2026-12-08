import React from 'react';
import { AmbientGlow } from '../src/components/AmbientGlow';
import {
  View,
  Text,
  StyleSheet,
  ScrollView,
  TouchableOpacity,
  ImageBackground,
} from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { Ionicons } from '@expo/vector-icons';
import { router } from 'expo-router';
import { useLanguageStore } from '../src/i18n';
import { ScreenEnter } from '../src/components';
import { COLORS, withAlpha } from '../src/theme/colors';

const BACKGROUND_IMAGE = 'https://images.unsplash.com/photo-1571161535093-e7642c4bd0c8?crop=entropy&cs=srgb&fm=jpg&ixid=M3w4NjAzMjh8MHwxfHNlYXJjaHwzfHxjYWxtJTIwbmF0dXJlJTIwbGFuZHNjYXBlfGVufDB8fHxibHVlfDE3Njk3OTQ3ODF8MA&ixlib=rb-4.1.0&q=85';

// The closed pilot's terms: what a company that joins with a code gets,
// what we ask of it, and what happens after the three months. Public, like
// the privacy policy, so it can be read before signing up.
export default function PilotAgreementScreen() {
  const { language } = useLanguageStore();

  // The version a company accepts is kept with its place in the pilot
  // (services/pilot.py AGREEMENT_VERSION) - change both together.
  const content = language === 'bg' ? {
    title: 'Пилотно споразумение',
    lastUpdated: 'Версия от 9 декември 2026 г.',
    sections: [
      {
        title: '1. Какво е пилотът',
        text: 'Пилотът е затворен тест на Фактура+ с ограничен брой фирми, поканени с код. Целта му е да покаже дали програмата помага в истинската работа на фирмите и какво трябва да се подобри.',
      },
      {
        title: '2. Срок',
        text: 'Пилотът трае 3 месеца от деня, в който фирмата влезе в него с кода. Точната дата виждате в екрана „AI кредити“. Можем да го удължим, като ви уведомим в приложението.',
      },
      {
        title: '3. Цена',
        text: 'По време на пилота програмата е безплатна. Не искаме банкова карта и нищо не се плаща автоматично.',
      },
      {
        title: '4. Какво получавате',
        text: 'Всички функции на програмата и 80 AI кредита на месец. Всяко AI действие, което пуснете сами - сканиране на фактура или Z-отчет, въпрос към асистента, внос на ведомост, съвет - струва 1 кредит. Линията на деня и подреждането на артикулите са безплатни.',
      },
      {
        title: '5. Какво молим от вас',
        text: '• Да използвате програмата в истинската си работа.\n• От 6-ата седмица да отговорите в приложението дали ще продължите след пилота. Отговорът не ви задължава.\n• Ако нещо не работи или ви липсва, да ни кажете.',
      },
      {
        title: '6. Програма в развитие',
        text: 'По време на пилота програмата се променя и в нея може да има грешки. AI разпознаването и отговорите на асистента са помощ, а не счетоводен или данъчен съвет - проверявайте ги, преди да ги запазите. Ако разходът за AI стане твърде голям или AI услугата има проблем, можем временно да спрем AI функциите за пилотните фирми. Тогава всичко останало работи с ръчно въвеждане, а кредитите ви не се харчат.',
      },
      {
        title: '7. След пилота',
        text: 'В края на пилота ще ви предложим „Основател“: план с 80 AI кредита на месец на цената на по-малкия план - 5,90 € на месец за 12 месеца. Плаща се наведнъж, за 3 или за 12 месеца, без абонамент и без автоматично подновяване. Ако не сте доволни, връщаме парите за първия платен месец.\n\nАко не изберете план, акаунтът минава в режим „само за четене“: всичко се вижда и може да се изтегли, но не се въвеждат нови данни и няма AI. С план продължавате оттам, където сте спрели.',
      },
      {
        title: '8. Вашите данни',
        text: 'Данните са на вашата фирма. Обработваме ги според Политиката за поверителност. Можете да ги изтеглите (Excel, PDF или пълно копие) и да изтриете акаунта си по всяко време. Краят на пилота не изтрива нищо. От пилота пазим кода, с който сте влезли, канала, от който идва той, и отговора ви от 6-ата седмица - за да оценим пилота.',
      },
      {
        title: '9. Прекратяване',
        text: 'Можете да спрете участието си по всяко време - като спрете да използвате програмата или като изтриете акаунта си. Можем да прекратим пилота по-рано, като ви уведомим в приложението; тогава данните ви остават достъпни според т. 7 и 8.',
      },
      {
        title: '10. Отговорност',
        text: 'По време на безплатния пилот програмата се предоставя „както е“. Доколкото законът позволява, не отговаряме за загуби от грешки в програмата или в AI разпознаването. Счетоводните и данъчните задължения остават на фирмата. За всичко останало важат Условията за ползване.',
      },
      {
        title: '11. Приемане',
        text: 'С регистрация с код за пилота или с въвеждане на такъв код по-късно приемате това споразумение. Записваме коя версия сте приели и кога.',
      },
    ],
  } : {
    title: 'Pilot Agreement',
    lastUpdated: 'Version of December 9, 2026',
    sections: [
      {
        title: '1. What the Pilot Is',
        text: 'The pilot is a closed test of Fakturaplus with a limited number of companies invited with a code. Its aim is to show whether the program helps in the companies\' real work and what needs to improve.',
      },
      {
        title: '2. Term',
        text: 'The pilot lasts 3 months from the day the company joins it with the code. You can see the exact date on the "AI credits" screen. We may extend it by telling you in the app.',
      },
      {
        title: '3. Price',
        text: 'During the pilot the program is free. We do not ask for a bank card and nothing is charged automatically.',
      },
      {
        title: '4. What You Get',
        text: 'All of the program\'s features and 80 AI credits a month. Every AI action you start yourself - scanning an invoice or a Z report, a question to the assistant, a payroll import, advice - costs 1 credit. The line of the day and grouping of items are free.',
      },
      {
        title: '5. What We Ask of You',
        text: '• To use the program in your real work.\n• From the sixth week, to answer in the app whether you will go on after the pilot. Your answer binds you to nothing.\n• To tell us if something does not work or is missing.',
      },
      {
        title: '6. A Program Still Being Built',
        text: 'During the pilot the program changes and may have errors. AI recognition and the assistant\'s answers are help, not accounting or tax advice - check them before you save. If the cost of AI grows too high or the AI service has a problem, we may pause the AI features for the pilot\'s companies for a while. Everything else then works by hand, and your credits are not spent.',
      },
      {
        title: '7. After the Pilot',
        text: 'At the end of the pilot we will offer you "Founder": a plan with 80 AI credits a month at the price of the smaller plan - 5.90 EUR a month for 12 months. It is paid at once, for 3 or 12 months, with no subscription and no automatic renewal. If you are not satisfied, we refund the first paid month.\n\nIf you do not choose a plan, the account becomes read-only: everything can be seen and downloaded, but no new data is entered and there is no AI. With a plan you go on from where you stopped.',
      },
      {
        title: '8. Your Data',
        text: 'The data belongs to your company. We process it according to the Privacy Policy. You can download it (Excel, PDF, or a full copy) and delete your account at any time. The end of the pilot deletes nothing. From the pilot we keep the code you joined with, the channel it came from, and your sixth-week answer - to evaluate the pilot.',
      },
      {
        title: '9. Ending',
        text: 'You can stop taking part at any time - by no longer using the program or by deleting your account. We may end the pilot early by telling you in the app; your data then remains available as in sections 7 and 8.',
      },
      {
        title: '10. Liability',
        text: 'During the free pilot the program is provided "as is". To the extent the law allows, we are not liable for losses from errors in the program or in AI recognition. Accounting and tax obligations remain with the company. For everything else the Terms of Service apply.',
      },
      {
        title: '11. Acceptance',
        text: 'By signing up with a pilot code, or by entering such a code later, you accept this agreement. We record which version you accepted and when.',
      },
    ],
  };

  return (
    <ScreenEnter>
    <ImageBackground source={{ uri: BACKGROUND_IMAGE }} style={styles.backgroundImage}>
      <View style={styles.overlay}>
        <AmbientGlow />
        <SafeAreaView style={styles.container} edges={['top']}>
          <View style={styles.header}>
            <TouchableOpacity style={styles.backButton} onPress={() => router.back()}>
              <Ionicons name="arrow-back" size={24} color="white" />
            </TouchableOpacity>
            <Text style={styles.headerTitle}>{content.title}</Text>
            <View style={styles.headerRight} />
          </View>

          <ScrollView style={styles.scrollView} showsVerticalScrollIndicator={false}>
            <Text style={styles.lastUpdated}>{content.lastUpdated}</Text>
            
            {content.sections.map((section, index) => (
              <View key={index} style={styles.section}>
                <Text style={styles.sectionTitle}>{section.title}</Text>
                <Text style={styles.sectionText}>{section.text}</Text>
              </View>
            ))}
            
            <View style={{ height: 40 }} />
          </ScrollView>
        </SafeAreaView>
      </View>
    </ImageBackground>
    </ScreenEnter>
  );
}

const styles = StyleSheet.create({
  backgroundImage: {
    flex: 1,
  },
  overlay: {
    flex: 1,
    backgroundColor: withAlpha(COLORS.background, 0.92),
  },
  container: {
    flex: 1,
  },
  header: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    paddingHorizontal: 16,
    paddingVertical: 12,
    borderBottomWidth: 1,
    borderBottomColor: COLORS.border,
  },
  backButton: {
    padding: 8,
  },
  headerTitle: {
    fontSize: 18,
    fontWeight: '600',
    color: 'white',
  },
  headerRight: {
    width: 40,
  },
  scrollView: {
    flex: 1,
    padding: 20,
  },
  lastUpdated: {
    fontSize: 12,
    color: COLORS.textMuted,
    marginBottom: 24,
  },
  section: {
    marginBottom: 24,
  },
  sectionTitle: {
    fontSize: 16,
    fontWeight: '600',
    color: COLORS.primary,
    marginBottom: 8,
  },
  sectionText: {
    fontSize: 14,
    color: COLORS.textSubtle,
    lineHeight: 22,
  },
});
