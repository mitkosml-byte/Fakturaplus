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

export default function TermsOfServiceScreen() {
  const { language } = useLanguageStore();
  
  const content = language === 'bg' ? {
    title: 'Условия за ползване',
    lastUpdated: 'Последна актуализация: 9 декември 2026 г.',
    sections: [
      {
        title: '1. Приемане на условията',
        text: 'С използването на Фактура+ вие приемате тези условия за ползване. Ако не сте съгласни с някое от условията, моля не използвайте приложението.',
      },
      {
        title: '2. Описание на услугата',
        text: 'Фактура+ е приложение за управление на фактури, дневен оборот, разходи, ведомости, работен график, дълготрайни активи и финансова отчетност за бизнеси в България. Услугата включва OCR сканиране на фактури (вкл. многостранични), автоматично изчисляване на ДДС, статистики и прогнози, AI асистент „Питай за числата си“, работа в екип с роли и права за достъп, работен график и отпуски, клиенти и вземания, „Лично тефтерче“, споделен календар и съобщения, бележки за членове на екипа, проследяване на цени, одитен лог, изчисляване на официалните празници, износ на данни и функционалност за износ/импорт на бекъп. AI функциите - сканиране на фактури и Z-отчети, асистентът, внос на ведомост и съвет за инвестициите - работят с AI кредити (вижте т. 6).',
      },
      {
        title: '3. Потребителски акаунт',
        text: 'Вие сте отговорни за:\n• Поддържане на конфиденциалност на акаунта\n• Всички дейности под вашия акаунт\n• Актуалност на информацията\n• Незабавно уведомяване при неоторизиран достъп\n• Данните, които въвеждате за други лица (служители, съдружници), включително уведомяването им, когато е приложимо по закон\n\nМожете да изтриете акаунта си по всяко време от Профил → Акаунт и сигурност - вижте т. 8 от Политиката за поверителност за точно какво се изтрива.',
      },
      {
        title: '4. Допустимо използване',
        text: 'Съгласявате се да НЕ:\n• Използвате услугата за незаконни цели\n• Нарушавате права на интелектуална собственост\n• Опитвате да получите неоторизиран достъп\n• Разпространявате зловреден софтуер\n• Претоварвате системата с автоматизирани заявки',
      },
      {
        title: '5. Интелектуална собственост',
        text: 'Всички права върху приложението, включително код, дизайн, лого и съдържание, принадлежат на Фактура+. Получавате ограничен лиценз за използване на услугата в рамките на вашата фирма.',
      },
      {
        title: '6. AI кредити, плащания и абонаменти',
        text: 'Всяко AI действие, което пуснете сами - сканиране на фактура или Z-отчет, въпрос към асистента, внос на ведомост, съвет - струва 1 AI кредит. Ако AI не върне резултат, кредитът се връща. Безплатните AI кредити за месеца се подновяват автоматично на 1-во число. AI кредитите (пакети или автоматично презареждане) и плановете се заплащат през Stripe. Автоматичното презареждане е текущ абонамент, който се подновява периодично, докато не го изключите от екрана „AI кредити“ - спирането важи занапред и не възстановява вече платени суми. Платени AI кредити не се възстановяват освен ако не е предвидено друго по закон.\n\nАко фирмата ви участва в пилота, за нея важи и Пилотното споразумение; при разлика то има предимство.',
      },
      {
        title: '7. Ограничение на отговорността',
        text: 'Услугата се предоставя "както е". Не гарантираме непрекъснатост или липса на грешки. Приложението е помощен инструмент - крайната отговорност за верността на счетоводните и данъчни резултати остава на потребителя/счетоводителя. AI асистентът „Питай за числата си“ и автоматичното разпознаване при сканиране дават информационни отговори, не професионален счетоводен или данъчен съвет - винаги проверявайте резултата. Не носим отговорност за:\n• Загуба на данни\n• Финансови загуби от използване на приложението\n• Грешки в изчисленията или в автоматично разпознатите от AI данни',
      },
      {
        title: '8. Прекратяване',
        text: 'Можем да прекратим или спрем достъпа ви по всяко време, без предупреждение, при нарушаване на тези условия.',
      },
      {
        title: '9. Промени в условията',
        text: 'Запазваме правото да променяме тези условия. При съществени промени ще бъдете уведомени чрез приложението.',
      },
      {
        title: '10. Приложимо право',
        text: 'Тези условия се уреждат от законодателството на Република България. Спорове се решават от компетентните съдилища в България.',
      },
    ],
  } : {
    title: 'Terms of Service',
    lastUpdated: 'Last updated: December 9, 2026',
    sections: [
      {
        title: '1. Acceptance of Terms',
        text: 'By using Fakturaplus, you accept these terms of service. If you do not agree with any of the terms, please do not use the application.',
      },
      {
        title: '2. Service Description',
        text: 'Fakturaplus is an application for managing invoices, daily revenue, expenses, payroll, work scheduling, fixed assets, and financial reporting for businesses in Bulgaria. The service includes OCR scanning of invoices (incl. multi-page ones), automatic VAT calculation, statistics and forecasts, the "Ask about your numbers" AI assistant, team collaboration with roles and access permissions, work scheduling and leave, customers and receivables, the personal "Wallet" ledger, a shared calendar and messaging, notes about team members, price tracking, an audit log, official-holiday calculation, data export, and backup export/import functionality. The AI features - scanning invoices and Z reports, the assistant, payroll import, and investment advice - run on AI credits (see section 6).',
      },
      {
        title: '3. User Account',
        text: "You are responsible for:\n• Maintaining account confidentiality\n• All activities under your account\n• Keeping information up to date\n• Immediately reporting unauthorized access\n• Any data you enter about other individuals (employees, co-owners), including notifying them where required by law\n\nYou can delete your account at any time from Profile → Account & Security - see section 8 of the Privacy Policy for exactly what gets deleted.",
      },
      {
        title: '4. Acceptable Use',
        text: 'You agree NOT to:\n• Use the service for illegal purposes\n• Violate intellectual property rights\n• Attempt unauthorized access\n• Distribute malicious software\n• Overload the system with automated requests',
      },
      {
        title: '5. Intellectual Property',
        text: 'All rights to the application, including code, design, logo, and content, belong to Fakturaplus. You receive a limited license to use the service within your company.',
      },
      {
        title: '6. AI Credits, Payments, and Subscriptions',
        text: 'Every AI action you start yourself - scanning an invoice or a Z report, a question to the assistant, a payroll import, advice - costs 1 AI credit. If the AI returns no result, the credit is given back. The month\'s free AI credits renew automatically on the 1st. AI credits (one-time packages or auto-reload) and plans are charged through Stripe. Auto-reload is a recurring subscription that renews periodically until you turn it off from the AI credits screen - turning it off applies going forward and does not refund amounts already charged. Purchased AI credits are non-refundable except where required by law.\n\nIf your company takes part in the pilot, the Pilot Agreement also applies to it; where the two differ, the agreement prevails.',
      },
      {
        title: '7. Limitation of Liability',
        text: 'The service is provided "as is". We do not guarantee uninterrupted or error-free operation. The app is a helper tool - final responsibility for the accuracy of accounting and tax results remains with the user/accountant. The "Ask about your numbers" AI assistant and the automatic recognition used while scanning give informational answers, not professional accounting or tax advice - always verify the result. We are not liable for:\n• Data loss\n• Financial losses from using the application\n• Errors in calculations or in AI-recognized data',
      },
      {
        title: '8. Termination',
        text: 'We may terminate or suspend your access at any time, without notice, for violation of these terms.',
      },
      {
        title: '9. Changes to Terms',
        text: 'We reserve the right to modify these terms. You will be notified of significant changes through the application.',
      },
      {
        title: '10. Governing Law',
        text: 'These terms are governed by the laws of the Republic of Bulgaria. Disputes are resolved by the competent courts in Bulgaria.',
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
