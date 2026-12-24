void reverse_array(int a[], int n)
{
  int i = 0;
  int j = n - 1;
  while (j > i)
  {
    int t = a[i];
    a[i] = a[j];
    a[j] = t;
    i++;
    j--;
  }

}


