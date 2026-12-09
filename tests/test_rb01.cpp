#include "iso8583_parser.hpp"

#include <algorithm>
#include <iostream>
#include <stdexcept>
#include <string>

using namespace payment_gateway;

// Copia de las funciones RB-01
// que actualmente están en session.cpp
bool digits(const std::string& s) {
    return !s.empty() && std::all_of(s.begin(),s.end(),[](unsigned char c){return c>='0' && c<='9';});
}
bool applies_rb01(const ParsedMessage& request) {
    const bool supported_request =
        request.mti == "0100" ||
        request.mti == "0200";

    return supported_request && request.present[14];
}
bool valid_transaction_date(const std::string& de13, int year) {
    if (de13.size() != 4 || !digits(de13)) return false;

    const int month = std::stoi(de13.substr(0, 2));
    const int day = std::stoi(de13.substr(2, 2));

    if (month < 1 || month > 12 || day < 1) return false;

    static const int days_per_month[] = {
        31, 28, 31, 30, 31, 30,
        31, 31, 30, 31, 30, 31
    };

    int max_days = days_per_month[month - 1];

    const bool leap_year = (year % 4 == 0 && year % 100 != 0) || (year % 400 == 0);

    if (month == 2 && leap_year) max_days = 29;

    return day <= max_days;
}
std::string validate_expiration(const ParsedMessage& request, int receipt_year) {
    if (!request.present[13] || !valid_transaction_date(request.fields[13], receipt_year)) {
        return "30";
    }

    if (!request.present[14] || request.fields[14].size() != 4 || !digits(request.fields[14])) {
        return "30";
    }

    const int expiration_year = 2000 + std::stoi(request.fields[14].substr(0, 2));
    const int expiration_month = std::stoi(request.fields[14].substr(2, 2));

    if (expiration_month < 1 || expiration_month > 12) return "30";

    const int transaction_month = std::stoi(request.fields[13].substr(0, 2));

    if (receipt_year > expiration_year ||
        (receipt_year == expiration_year &&
         transaction_month > expiration_month)) {
        return "54";
    }

    return "";
}
size_t assertions = 0;

void check(bool condition, const std::string& why) {
    ++assertions;
    if (!condition) {
        throw std::runtime_error(why);
    }
}

void test_applicability() {
    ParsedMessage request{};

    // 0100 con DE14: aplica
    request.mti = "0100";
    request.present[14] = true;
    check(applies_rb01(request), "0100 with DE14 should apply");

    // 0200 con DE14: aplica
    request.mti = "0200";
    check(applies_rb01(request), "0200 with DE14 should apply");

    // 0200 sin DE14: no aplica
    request.present[14] = false;
    check(!applies_rb01(request), "0200 without DE14 should not apply");

    // Advice: no aplica
    request.mti = "0220";
    request.present[14] = true;
    check(!applies_rb01(request), "0220 should not apply");

    // Reversal: no aplica
    request.mti = "0420";
    check(!applies_rb01(request), "0420 should not apply");

    // Responses: no aplican
    request.mti = "0110";
    check(!applies_rb01(request), "0110 should not apply");

    request.mti = "0210";
    check(!applies_rb01(request), "0210 should not apply");
}

void test_transaction_dates() {
    // Fechas válidas
    check(valid_transaction_date("0101", 2024), "January 1 should be valid");
    check(valid_transaction_date("1231", 2024), "December 31 should be valid");
    check(valid_transaction_date("0229", 2024), "February 29 should be valid in leap year");
    check(valid_transaction_date("0430", 2024), "April 30 should be valid");

    // Fechas inválidas
    check(!valid_transaction_date("1301", 2024), "Month 13 should be invalid");
    check(!valid_transaction_date("0132", 2024), "January 32 should be invalid");
    check(!valid_transaction_date("0431", 2024), "April 31 should be invalid");
    check(!valid_transaction_date("0229", 2023), "February 29 should be invalid in non-leap year");
    check(!valid_transaction_date("0001", 2024), "Month 00 should be invalid");
    check(!valid_transaction_date("0100", 2024), "Day 00 should be invalid");

    // Formatos inválidos
    check(!valid_transaction_date("123", 2024), "Three digits should be invalid");
    check(!valid_transaction_date("12345", 2024), "Five digits should be invalid");
    check(!valid_transaction_date("ABCD", 2024), "Non-numeric date should be invalid");
    check(!valid_transaction_date("", 2024), "Empty date should be invalid");
}

ParsedMessage make_request(const std::string& de13,
                           const std::string& de14) {
    ParsedMessage request{};

    request.mti = "0200";
    request.present[13] = true;
    request.present[14] = true;
    request.fields[13] = de13;
    request.fields[14] = de14;

    return request;
}
void test_expiration() {
    // Tarjeta válida durante el mes de expiración
    auto request = make_request("0601", "2406");
    check(validate_expiration(request, 2024) == "","Card should be valid during expiration month");

    // Tarjeta válida antes de su mes de expiración
    request = make_request("0501", "2406");
    check(validate_expiration(request, 2024) == "","Card should be valid before expiration month");

    // Tarjeta expirada: transacción posterior al mes de expiración
    request = make_request("0701", "2406");
    check(validate_expiration(request, 2024) == "54","Expired card should return response code 54");

    // Tarjeta expirada: año posterior
    request = make_request("0101", "2312");
    check(validate_expiration(request, 2024) == "54","Card expired in previous year should return 54");

    // Cambio de año: tarjeta válida hasta diciembre
    request = make_request("1201", "2412");
    check(validate_expiration(request, 2024) == "","Card should be valid in December expiration month");

    // DE13 ausente
    request = make_request("0601", "2406");
    request.present[13] = false;
    check(validate_expiration(request, 2024) == "30","Missing DE13 should return response code 30");

    // DE13 inválido
    request = make_request("0431", "2406");
    check(validate_expiration(request, 2024) == "30","Invalid DE13 should return response code 30");

    // DE14 ausente
    request = make_request("0601", "2406");
    request.present[14] = false;
    check(validate_expiration(request, 2024) == "30","Missing DE14 should return response code 30");

    // DE14 con formato inválido
    request = make_request("0601", "24A6");
    check(validate_expiration(request, 2024) == "30","Non-numeric DE14 should return response code 30");

    request = make_request("0601", "246");
    check(validate_expiration(request, 2024) == "30","Invalid DE14 length should return response code 30");

    // Mes de expiración inválido
    request = make_request("0601", "2413");
    check(validate_expiration(request, 2024) == "30","Invalid expiration month should return response code 30");
}

int main() {
    try {
        test_applicability();
        test_transaction_dates();
        test_expiration();

        std::cout << "PASS: RB-01 tests; " << assertions << " assertions\n";
    }
    catch (const std::exception& ex) {
        std::cerr << "FAIL: " << ex.what() << " after " << assertions << " assertions\n";
        return 1;
    }

    return 0;
}