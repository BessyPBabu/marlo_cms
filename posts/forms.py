import logging

from django import forms

from .models import Post
from .validators import validate_content, validate_title

logger = logging.getLogger(__name__)


class PostForm(forms.ModelForm):
    class Meta:
        model   = Post
        fields  = ('title', 'content', 'cover_image', 'status')
        widgets = {
            'content': forms.Textarea(attrs={'rows': 15, 'class': 'rich-editor'}),
            'title':   forms.TextInput(attrs={'placeholder': 'Post title...'}),
        }

    def clean_title(self):
        return validate_title(self.cleaned_data.get('title'))

    def clean_content(self):
        return validate_content(self.cleaned_data.get('content'))
