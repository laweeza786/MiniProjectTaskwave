from django import forms
from django.core.validators import validate_email
from django.core.exceptions import ValidationError
from apps.users.models import User


class LoginForm(forms.Form):
    email = forms.EmailField(
        widget=forms.EmailInput(attrs={
            'class': 'form-control',
            'placeholder': 'Enter your corporate email',
            'autocomplete': 'email',
            'id': 'email'
        })
    )
    password = forms.CharField(
        widget=forms.PasswordInput(attrs={
            'class': 'form-control',
            'placeholder': 'Enter your password',
            'autocomplete': 'current-password',
            'id': 'password'
        })
    )
    remember_me = forms.BooleanField(required=False, widget=forms.CheckboxInput(attrs={'class': 'form-check-input'}))

    def clean_email(self):
        return self.cleaned_data['email'].strip().lower()


class ForgotPasswordForm(forms.Form):
    email = forms.CharField(
        widget=forms.EmailInput(attrs={
            'class': 'form-control',
            'placeholder': 'Enter your registered email address',
            'id': 'reset_email'
        })
    )

    def clean_email(self):
        email = (self.cleaned_data.get('email') or '').strip().lower()
        try:
            validate_email(email)
        except ValidationError:
            raise forms.ValidationError('Please enter a valid email address (e.g. name@domain.com).')
        if not User.objects.filter(email__iexact=email, is_active=True).exists():
            raise forms.ValidationError('No active account found with this email address.')
        return email


class SetNewPasswordForm(forms.Form):
    new_password = forms.CharField(
        widget=forms.PasswordInput(attrs={
            'class': 'form-control',
            'placeholder': 'Enter new password (min. 8 characters)',
            'id': 'new_password'
        }),
        min_length=8
    )
    confirm_password = forms.CharField(
        widget=forms.PasswordInput(attrs={
            'class': 'form-control',
            'placeholder': 'Confirm new password',
            'id': 'confirm_password'
        }),
        min_length=8
    )

    def clean(self):
        cleaned_data = super().clean()
        p1 = cleaned_data.get('new_password')
        p2 = cleaned_data.get('confirm_password')
        if p1 and p2 and p1 != p2:
            raise forms.ValidationError("Passwords do not match.")
        return cleaned_data


class ActivateAccountForm(forms.Form):
    first_name = forms.CharField(
        max_length=100,
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'First Name'})
    )
    last_name = forms.CharField(
        max_length=100,
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Last Name'})
    )
    password = forms.CharField(
        widget=forms.PasswordInput(attrs={'class': 'form-control', 'placeholder': 'Create Password'}),
        min_length=8
    )
    confirm_password = forms.CharField(
        widget=forms.PasswordInput(attrs={'class': 'form-control', 'placeholder': 'Confirm Password'}),
        min_length=8
    )

    def clean(self):
        cleaned_data = super().clean()
        if cleaned_data.get('password') != cleaned_data.get('confirm_password'):
            raise forms.ValidationError("Passwords do not match.")
        return cleaned_data


class SignUpForm(forms.Form):
    first_name = forms.CharField(
        max_length=100,
        widget=forms.TextInput(attrs={
            'class': 'auth-input-field auth-input-plain',
            'placeholder': 'First name',
            'id': 'signup_first_name',
        })
    )
    last_name = forms.CharField(
        max_length=100,
        widget=forms.TextInput(attrs={
            'class': 'auth-input-field auth-input-plain',
            'placeholder': 'Last name',
            'id': 'signup_last_name',
        })
    )
    email = forms.CharField(
        max_length=254,
        widget=forms.TextInput(attrs={
            'class': 'auth-input-field',
            'placeholder': 'Enter your email or ID',
            'autocomplete': 'email',
            'id': 'signup_email',
        })
    )
    designation = forms.ChoiceField(
        choices=[('', 'Select role...')] + User.DESIGNATION_CHOICES,
        widget=forms.Select(attrs={
            'class': 'auth-input-field auth-select-field',
            'id': 'signup_designation',
        })
    )
    qualification = forms.ChoiceField(
        choices=[('', 'Select qualification...')] + User.QUALIFICATION_CHOICES,
        widget=forms.Select(attrs={
            'class': 'auth-input-field auth-select-field',
            'id': 'signup_qualification',
        })
    )
    specialization = forms.CharField(
        max_length=150,
        required=False,
        widget=forms.TextInput(attrs={
            'class': 'auth-input-field auth-input-plain',
            'placeholder': 'Enter custom course / field',
            'id': 'signup_specialization',
        })
    )
    institution = forms.CharField(
        max_length=200,
        required=False,
        widget=forms.TextInput(attrs={
            'class': 'auth-input-field auth-input-plain',
            'placeholder': 'School / University / Org',
            'id': 'signup_institution',
        })
    )
    password = forms.CharField(
        min_length=8,
        widget=forms.PasswordInput(attrs={
            'class': 'auth-input-field',
            'placeholder': 'Min. 8 characters',
            'autocomplete': 'new-password',
            'id': 'signup_password',
        })
    )
    confirm_password = forms.CharField(
        min_length=8,
        widget=forms.PasswordInput(attrs={
            'class': 'auth-input-field',
            'placeholder': 'Re-enter password',
            'autocomplete': 'new-password',
            'id': 'signup_confirm_password',
        })
    )

    def clean_email(self):
        email = self.cleaned_data['email'].strip().lower()
        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError(
                'An account with this email is already registered. Please sign in instead.'
            )
        return email

    def clean(self):
        cleaned_data = super().clean()
        password = cleaned_data.get('password')
        confirm_password = cleaned_data.get('confirm_password')
        if password and confirm_password and password != confirm_password:
            self.add_error('confirm_password', 'Passwords do not match.')
        return cleaned_data
